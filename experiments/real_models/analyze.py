#!/usr/bin/env python3
"""Reconstruct outcomes from fixture records; no runtime or model-driver imports."""
import argparse
from collections import defaultdict, Counter
import csv
import json
from pathlib import Path
from statistics import median
from environment import assess


def analyze_directory(out):
    out=Path(out);manifest=json.loads((out/'manifest.json').read_text())
    cases={c['id']:c for c in json.loads((out/'cases.json').read_text())}
    rows={r['trial_id']:r for r in map(json.loads,(out/'trials.jsonl').read_text().splitlines())}
    calls={r['id']:r for r in map(json.loads,(out/'calls.jsonl').read_text().splitlines())}
    templates=json.loads((out/'templates.json').read_text())
    summaries=defaultdict(Counter);times=defaultdict(list);outcomes=[]
    def usage(ids):
        selected=[calls[i] for i in ids]
        return {'planner_requests':len(selected),'generation_calls':sum(r['execution_mode']=='live_api' for r in selected),
                'input_tokens_observed':sum(r.get('input_tokens',0) for r in selected),
                'output_tokens_observed':sum(r.get('output_tokens',0) for r in selected),
                'requests_without_usage':sum('input_tokens' not in r for r in selected),
                'cost_upper_usd':sum(r.get('cost_upper_usd',r.get('reserved_usd',0)) for r in selected),
                'generation_latency_seconds':sum(r.get('api_latency_seconds',0) for r in selected)}
    for item in manifest['trials']:
        key=item['provider']+'/'+item['model']+'/'+item['policy'];counts=summaries[key]
        counts['planned_trials']+=1
        row=rows.get(item['trial_id'])
        if row:
            score=assess(cases[row['case_id']],row['records'],row['status'])
            u=usage(row['model_call_ids']);counts.update(u)
            counts['started_trials']+=1;counts[row['status']]+=1
            counts.update({k:int(v) for k,v in score.items()})
            times[key].append(row['wall_seconds'])
            status=row['status']
        else:
            counts['not_started']+=1;status='not_started'
            score={'verified_complete':False,'false_success':False,'wrong_effects':0,'duplicate_effects':0,'correct_terminal':False}
            u=usage([])
        outcomes.append({**item,'family':cases[item['case_id']]['family'],'condition':cases[item['case_id']]['condition'],
                         'status':status,**score,**u})
    result={}
    for key,counts in summaries.items():
        provider,model,policy=key.split('/')
        setup_ids=[]
        if policy in ('static_reuse','device_reuse'):
            setup_ids=[identifier for identifier,call in calls.items() if call['provider']==provider
                       and call.get('context',{}).get('policy')=='shared_template_construction']
        setup=usage(setup_ids)
        counts['setup_allocated_planner_requests']=setup['planner_requests']
        counts['setup_allocated_input_tokens']=setup['input_tokens_observed']
        counts['setup_allocated_output_tokens']=setup['output_tokens_observed']
        counts['setup_allocated_cost_upper_usd']=setup['cost_upper_usd']
        counts['setup_allocated_requests_without_usage']=setup['requests_without_usage']
        result[key]=dict(counts)
        successes=counts['verified_complete']
        result[key]['all_attempt_cost_upper_per_verified_completion_usd']=(counts['cost_upper_usd']+setup['cost_upper_usd'])/successes if successes else None
        result[key]['median_trial_wall_seconds']=median(times[key]) if times[key] else None
    summary={'execution_mode':manifest['execution_mode'],'run_status':manifest['status'],'groups':result,
             'actual_network_cost_upper_usd':manifest['observed_cost_upper_usd']+manifest['unresolved_reservations_usd'],
             'interpretation':'Exploratory selected cases; no inferential confidence intervals or physical-device claims. Never pool token counts across models.',
             'setup_accounting':'One frozen model-generated library is shared by both reuse arms. Each reuse arm is allocated its full construction cost once; actual network spending counts those requests only once.',
             'budget_limitations':'This run uses conservative list-price reservations and stops on unknown/over-bound usage. It is not a provider invoice or a limit on unrelated account activity.'}
    (out/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    with (out/'outcomes.csv').open('w') as f:
        writer=csv.DictWriter(f,fieldnames=list(outcomes[0]));writer.writeheader();writer.writerows(outcomes)
    banner='OFFLINE HARNESS CHECK — NO REAL MODEL WAS CALLED' if manifest['execution_mode']=='offline_stub' else 'LIVE API PILOT — EXPLORATORY SYNTHETIC WORKFLOWS'
    lines=[banner,'',f'Status: {manifest["status"]}',f'Planned trials: {len(manifest["trials"])}; recorded: {len(rows)}','']
    for key,counts in result.items():
        lines += [key,f'  Verified complete: {counts.get("verified_complete",0)}/{counts["planned_trials"]}; correct terminal outcome: {counts.get("correct_terminal",0)}',
                  f'  False success: {counts.get("false_success",0)}; wrong effects: {counts.get("wrong_effects",0)}; duplicates: {counts.get("duplicate_effects",0)}',
                  f'  Generation calls: {counts.get("generation_calls",0)}; observed input/output tokens: {counts.get("input_tokens_observed",0)}/{counts.get("output_tokens_observed",0)}',
                  f'  Missing usage records: {counts.get("requests_without_usage",0)}; not started: {counts.get("not_started",0)}','']
    lines += [summary['setup_accounting'],summary['interpretation'],summary['budget_limitations']]
    (out/'report.txt').write_text('\n'.join(lines)+'\n')
    return summary


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True)
    analyze_directory(p.parse_args().out)
