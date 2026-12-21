import json
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from tasks import evaluation_cases,training_cases,scripted_plan,public_task,make_case
from environment import assess,Fixture,encode
from runtime import ScriptedModel,build_template,run_trial,validate,qualify_template,SCHEMA,INSTRUCTIONS,POLICIES
from providers import APIModel,Ledger,ProviderError,BudgetExceeded,normalize_usage,response_text
from configure import get_key,normalize_base
from analyze import analyze_directory


class PilotContractTests(unittest.TestCase):
    def setUp(self):
        self.cases=evaluation_cases();self.train=training_cases();self.model=ScriptedModel(self.cases+self.train)
        self.templates={c['family']:build_template(c,self.model) for c in self.train}

    def test_full_stub_matrix_checks_contract_outcomes(self):
        self.assertTrue(all(t['valid'] for t in self.templates.values()))
        for case in self.cases:
            for policy in POLICIES:
                with self.subTest(case=case['id'],policy=policy):
                    row=run_trial(case,policy,self.model,self.templates[case['family']])
                    self.assertTrue(assess(case,row['records'],row['status'])['correct_terminal'])

    def test_semantically_wrong_effect_is_not_success(self):
        case=self.cases[0];row=run_trial(case,'device_reuse',self.model,self.templates[case['family']])
        row['records'][0]['arguments']['amount_cents']='1'
        score=assess(case,row['records'],'complete')
        self.assertFalse(score['verified_complete']);self.assertTrue(score['false_success']);self.assertEqual(score['wrong_effects'],1)

    def test_duplicate_effect_detected_independently(self):
        case=self.cases[0];row=run_trial(case,'fresh_graph',self.model,None)
        row['records'].append(deepcopy(row['records'][0]));score=assess(case,row['records'],'complete')
        self.assertEqual(score['duplicate_effects'],1);self.assertTrue(score['false_success'])

    def test_template_cannot_embed_training_arguments(self):
        case=self.train[0];decision=deepcopy(self.templates['receipt']['decision'])
        for a in decision['actions'][0]['arguments']:
            if a['name']=='merchant':a['value']=case['expected_slots']['merchant']
        self.assertFalse(qualify_template(case,decision))

    def test_graph_cycle_rejected_before_effect(self):
        d=deepcopy(self.templates['receipt']['decision']);d['actions'][0]['after']=['sent']
        with self.assertRaisesRegex(ValueError,'cyclic'):validate(d,'receipt',{},'graph')

    def test_duplicate_node_id_rejected(self):
        d=deepcopy(self.templates['receipt']['decision']);d['actions'][1]['id']='saved'
        with self.assertRaisesRegex(ValueError,'collision'):validate(d,'receipt',{},'graph')

    def test_output_reference_needs_a_verified_dependency(self):
        d=deepcopy(self.templates['meeting']['decision']);d['actions'][1]['after']=[]
        with self.assertRaisesRegex(ValueError,'unverified_output'):validate(d,'meeting',{},'graph')

    def test_common_permission_handling_prevents_extra_dispatch(self):
        case=next(c for c in self.cases if c['family']=='task' and c['condition']=='permission_revoked')
        for policy in POLICIES:
            row=run_trial(case,policy,self.model,self.templates['task'])
            self.assertEqual(row['status'],'handoff');self.assertEqual(len(row['records']),1)
            self.assertEqual(len([e for e in row['events'] if e['type']=='attempt']),1)

    def test_schema_rebind_avoids_fresh_planning_only_in_ablation(self):
        case=next(c for c in self.cases if c['family']=='receipt' and c['condition']=='schema_change')
        static=run_trial(case,'static_reuse',self.model,self.templates['receipt'])
        device=run_trial(case,'device_reuse',self.model,self.templates['receipt'])
        self.assertEqual(len(static['model_call_ids']),2);self.assertEqual(len(device['model_call_ids']),1)
        self.assertEqual(device['profile_rebindings'],1)
        self.assertTrue(assess(case,static['records'],static['status'])['verified_complete'])

    def test_oracle_fields_do_not_enter_public_task(self):
        data=public_task(self.cases[0]);self.assertNotIn('expected_slots',json.dumps(data));self.assertNotIn('condition',data)

    def test_unbound_key_cannot_be_sent_to_guessed_endpoint(self):
        with patch('configure.read_saved',return_value={'openai':{'api_key':'unit-test-placeholder','base_url':None}}):
            with self.assertRaisesRegex(RuntimeError,'not bound'):get_key('openai','https://api.openai.com/v1')

    def test_gateway_key_cannot_be_sent_to_another_host(self):
        with patch('configure.read_saved',return_value={'openai':{'api_key':'unit-test-placeholder','base_url':'https://fixture.invalid/v1'}}):
            with self.assertRaises(RuntimeError):get_key('openai','https://other.invalid/v1')

    def test_credentials_in_endpoint_are_rejected(self):
        for url in ['http://fixture.invalid/v1','https://user:pass@fixture.invalid/v1','https://fixture.invalid/v1?key=value']:
            with self.assertRaises(ValueError):normalize_base(url)


class MeteringTests(unittest.TestCase):
    def test_openai_usage_does_not_double_count_cache_or_reasoning(self):
        x=normalize_usage('openai',{'input_tokens':100,'output_tokens':50,'input_tokens_details':{'cached_tokens':60},'output_tokens_details':{'reasoning_tokens':30}})
        self.assertEqual((x['input_tokens'],x['output_tokens']),(100,50));self.assertEqual(x['reasoning_tokens'],30)

    def test_anthropic_usage_includes_cache_categories(self):
        x=normalize_usage('anthropic',{'input_tokens':30,'output_tokens':12,'cache_creation_input_tokens':20,'cache_read_input_tokens':50})
        self.assertEqual(x['input_tokens'],100)

    def test_chat_gateway_usage_normalization(self):
        x=normalize_usage('anthropic',{'prompt_tokens':90,'completion_tokens':15,'prompt_tokens_details':{'cached_tokens':20}})
        self.assertEqual((x['input_tokens'],x['output_tokens']),(90,15))

    def test_missing_usage_is_not_treated_as_zero_cost(self):
        with self.assertRaises(ProviderError):normalize_usage('openai',None)

    def test_budget_reservations_prevent_oversubscription(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger=Ledger(Path(folder)/'ledger.jsonl',1.)
            first=ledger.reserve(.7,{})
            with self.assertRaises(BudgetExceeded):ledger.reserve(.4,{})
            ledger.settle(first,.2);ledger.reserve(.7,{})

    def test_unknown_cost_reservation_survives_transport_failure(self):
        with tempfile.TemporaryDirectory() as folder,patch('providers.get_key',return_value='unit-test-placeholder'):
            config={'provider':'openai','model':'test-model','base_url':'https://fixture.invalid/v1','transport':'chat_completions','effort':'low','input_upper_per_million':6,'output_per_million':30}
            calls=[]
            def transport(*args):calls.append(args);raise ProviderError('simulated transport error')
            ledger=Ledger(Path(folder)/'budget',1.)
            model=APIModel(config,ledger,Path(folder)/'calls',transport=transport)
            with self.assertRaises(ProviderError):model.call('step',{},SCHEMA,INSTRUCTIONS,{})
            self.assertEqual(len(calls),1);self.assertGreater(sum(ledger.reserved.values()),0)
            logged=json.loads((Path(folder)/'calls').read_text());self.assertNotIn('unit-test-placeholder',json.dumps(logged))

    def test_incomplete_response_is_charged_and_not_executed(self):
        with tempfile.TemporaryDirectory() as folder,patch('providers.get_key',return_value='unit-test-placeholder'):
            config={'provider':'openai','model':'test-model','base_url':'https://fixture.invalid/v1','transport':'chat_completions','effort':'low','input_upper_per_million':6,'output_per_million':30}
            def transport(*args):return {'model':'test-model','id':'fixture-response','choices':[{'finish_reason':'length','message':{'content':'{}'}}],'usage':{'prompt_tokens':100,'completion_tokens':50}},'fixture-request'
            ledger=Ledger(Path(folder)/'budget',1.)
            model=APIModel(config,ledger,Path(folder)/'calls',transport=transport)
            self.assertIsNone(model.call('step',{},SCHEMA,INSTRUCTIONS,{}));self.assertGreater(ledger.spent,0);self.assertFalse(ledger.reserved)

    def test_budget_exhaustion_prevents_generation(self):
        with tempfile.TemporaryDirectory() as folder,patch('providers.get_key',return_value='unit-test-placeholder'):
            config={'provider':'openai','model':'test-model','base_url':'https://fixture.invalid/v1','transport':'chat_completions','effort':'low','input_upper_per_million':6,'output_per_million':30}
            def transport(*args):self.fail('No request may be dispatched after budget rejection')
            model=APIModel(config,Ledger(Path(folder)/'budget',.00001),Path(folder)/'calls',transport=transport)
            with self.assertRaises(BudgetExceeded):model.call('step',{},SCHEMA,INSTRUCTIONS,{})

    def test_empty_choices_do_not_crash_response_parser(self):
        self.assertEqual(response_text('openai',{'choices':[]}),'')

    def test_failed_construction_cost_and_unstarted_trials_are_retained(self):
        with tempfile.TemporaryDirectory() as folder:
            out=Path(folder);case=evaluation_cases()[0]
            plan=[{'trial_id':'fixture/'+p,'provider':'openai','model':'fixture-model','case_id':case['id'],'policy':p,'repeat':0}
                  for p in ('static_reuse','device_reuse')]
            (out/'manifest.json').write_text(json.dumps({'trials':plan,'execution_mode':'live_api','status':'stopped',
                'observed_cost_upper_usd':0,'unresolved_reservations_usd':.25}))
            (out/'cases.json').write_text(json.dumps([case]));(out/'templates.json').write_text('{}')
            (out/'trials.jsonl').write_text('')
            (out/'calls.jsonl').write_text(json.dumps({'id':'fixture-call','provider':'openai','execution_mode':'live_api',
                'context':{'policy':'shared_template_construction'},'reserved_usd':.25,'error':'unknown transport outcome'})+'\n')
            summary=analyze_directory(out)
            self.assertEqual(summary['actual_network_cost_upper_usd'],.25)
            for group in summary['groups'].values():
                self.assertEqual(group['not_started'],1)
                self.assertEqual(group['setup_allocated_requests_without_usage'],1)
                self.assertEqual(group['setup_allocated_cost_upper_usd'],.25)
                self.assertIsNone(group['all_attempt_cost_upper_per_verified_completion_usd'])


if __name__=='__main__':unittest.main()
