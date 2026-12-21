#!/usr/bin/env python3
"""Run an explicitly budgeted live pilot or a clearly labeled offline infrastructure check."""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import random
import sys
from configure import get_key, saved_endpoint, OFFICIAL_BASES
from providers import APIModel, Ledger, BudgetExceeded, ProviderError, append_json
from tasks import evaluation_cases, training_cases
from runtime import POLICIES, ScriptedModel, build_template, run_trial

ROOT=Path(__file__).resolve().parent


def main():
    parser=argparse.ArgumentParser()
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--live',action='store_true');mode.add_argument('--dry-run',action='store_true')
    parser.add_argument('--provider',choices=['both','openai','anthropic'],default='both')
    parser.add_argument('--budget-usd',type=float)
    parser.add_argument('--config',type=Path,default=ROOT/'models.json')
    parser.add_argument('--smoke',action='store_true',help='Two receipt tasks: nominal and schema change')
    parser.add_argument('--repeats',type=int,default=1)
    parser.add_argument('--seed',type=int,default=20261025)
    parser.add_argument('--max-output-tokens',type=int,default=4096)
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    if not 1<=args.repeats<=5:parser.error('Use 1–5 pilot repeats')
    if not 512<=args.max_output_tokens<=8192:parser.error('Output limit must be 512–8192')
    configuration=json.loads(args.config.read_text())
    configs=configuration['models']
    configs=[c for c in configs if args.provider=='both' or c['provider']==args.provider]
    if args.live:
        if args.budget_usd is None or not 0<args.budget_usd<=100:parser.error('Live runs require an explicit finite budget of at most US$100')
        missing=[c['provider'] for c in configs if not get_key(c['provider'])]
        if missing:parser.error('Configure keys first: '+', '.join(missing)+'; no API calls made')
        for config in configs:
            config['base_url']=config.get('base_url') or saved_endpoint(config['provider'])
            if not config['base_url']:parser.error('Gateway API URL is pending for '+config['provider']+'; no API calls made')
            if configuration.get('endpoint_policy')=='official_only' and config['base_url']!=OFFICIAL_BASES[config['provider']]:
                parser.error('Direct-provider pricing cannot be used for a gateway; use its explicit configuration')
            try:get_key(config['provider'],config['base_url'])
            except RuntimeError as exc:parser.error(str(exc))
    args.out=args.out.resolve();args.out.mkdir(parents=True,exist_ok=False)
    cases=evaluation_cases()
    if args.smoke:cases=[c for c in cases if c['family']=='receipt' and c['condition'] in ('nominal','schema_change')]
    train=[c for c in training_cases() if c['family'] in {c['family'] for c in cases}]
    (args.out/'cases.json').write_text(json.dumps(cases,indent=2)+'\n')
    (args.out/'training-cases.json').write_text(json.dumps(train,indent=2)+'\n')
    if args.live:
        ledger=Ledger(args.out/'budget.jsonl',args.budget_usd)
        models=[APIModel(c,ledger,args.out/'calls.jsonl',max_output=args.max_output_tokens) for c in configs]
    else:
        ledger=None;models=[ScriptedModel(cases+train)]
    randomizer=random.Random(args.seed)
    plan=[]
    for repeat in range(args.repeats):
        case_order=list(cases);randomizer.shuffle(case_order)
        for case in case_order:
            cells=[(m,p) for m in models for p in POLICIES];randomizer.shuffle(cells)
            for model,policy in cells:
                plan.append({'trial_id':f'{model.provider}/{case["id"]}/{policy}/r{repeat}',
                             'provider':model.provider,'model':model.model,'case_id':case['id'],'policy':policy,'repeat':repeat})
    manifest={'created_utc':datetime.now(timezone.utc).isoformat(),'execution_mode':'live_api' if args.live else 'offline_stub',
              'status':'planned','seed':args.seed,'repeats':args.repeats,'budget_usd':args.budget_usd if args.live else 0,
              'models':configs if args.live else [{'provider':'offline_stub','model':'known_answer_fixture'}],
              'max_output_tokens':args.max_output_tokens,'trials':plan,'python':platform.python_version(),'platform':platform.platform(),
              'source_sha256':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in ROOT.iterdir() if p.suffix in ('.py','.json')},
              'scope':'Exploratory pilot on three constructed workflow families; no physical-device, native-app or external-benchmark claim'}
    (args.out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    (args.out/'trials.jsonl').touch();(args.out/'calls.jsonl').touch(exist_ok=True)
    templates={};abort=None;done=0
    try:
        # Build and qualify every reusable procedure before any evaluation begins.
        for model in models:
            for case in train:
                templates[model.provider+'/'+case['family']]=build_template(case,model)
        (args.out/'templates.json').write_text(json.dumps(templates,indent=2)+'\n')
        manifest['template_sha256']=hashlib.sha256((args.out/'templates.json').read_bytes()).hexdigest()
        (args.out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
        by_id={c['id']:c for c in cases};by_provider={m.provider:m for m in models}
        for item in plan:
            case=by_id[item['case_id']];model=by_provider[item['provider']]
            row=run_trial(case,item['policy'],model,templates.get(model.provider+'/'+case['family']))
            row.update(trial_id=item['trial_id'],repeat=item['repeat'],execution_mode=manifest['execution_mode'])
            append_json(args.out/'trials.jsonl',row);done+=1
            print(f'{done}/{len(plan)} {model.provider} {case["family"]}/{case["condition"]} {item["policy"]}: {row["status"]}',flush=True)
            if row['abort']:abort=row['abort'];break
    except (BudgetExceeded,ProviderError) as exc:
        abort=str(exc)
    except Exception as exc:
        abort='harness_error:'+type(exc).__name__
        raise
    finally:
        if not args.live:
            for m in models:
                for row in m.calls:append_json(args.out/'calls.jsonl',row)
        if not (args.out/'templates.json').exists():(args.out/'templates.json').write_text(json.dumps(templates,indent=2)+'\n')
        manifest.update(status='stopped' if abort else 'completed',stop_reason=abort,completed_trials=done,
                        finished_utc=datetime.now(timezone.utc).isoformat(),
                        observed_cost_upper_usd=ledger.spent if ledger else 0,
                        unresolved_reservations_usd=sum(ledger.reserved.values()) if ledger else 0)
        (args.out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    from analyze import analyze_directory
    analyze_directory(args.out)
    print('Mode:',manifest['execution_mode'],'; report:',args.out/'report.txt')
    if abort:print('Stopped:',abort);return 2
    return 0


if __name__=='__main__':sys.exit(main())
