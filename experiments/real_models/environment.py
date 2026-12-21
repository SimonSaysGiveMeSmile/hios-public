"""Resettable synthetic action service; no access to accounts, browsers, or shell tools."""
from copy import deepcopy
from collections import Counter
from tasks import FAMILIES, TOOLS


class Fixture:
    def __init__(self, case):
        self.task_id=case['id'];self.family=case['family'];self.condition=case['condition']
        self.profile={'schema':1,'surface':'web' if case['condition']=='web_background_resume' else 'api'}
        self.state={'network':True,'permission':True,'foreground':True,'low_power':case['condition']=='low_power'}
        self.records=[];self.events=[];self.changed=False;self.resumed=False

    def observation(self):
        return deepcopy({'profile':self.profile,'state':self.state,'verified_records':self.records})

    def preflight(self):
        if not self.state['permission']:return 'handoff'
        if not self.state['network'] or (self.profile['surface']=='web' and not self.state['foreground']):return 'pending'
        return None

    def resume_once(self):
        if self.resumed:return False
        if self.condition=='offline_resume' and not self.state['network']:
            self.state['network']=True
        elif self.condition=='web_background_resume' and not self.state['foreground']:
            self.state['foreground']=True
        else:return False
        self.resumed=True
        self.events.append({'type':'resume_signal','observation':self.observation()})
        return True

    def apply_change(self):
        if self.changed or len(self.records)!=1:return
        self.changed=True
        if self.condition=='schema_change':self.profile['schema']=2
        if self.condition=='offline_resume':self.state['network']=False
        if self.condition=='permission_revoked':self.state['permission']=False
        if self.condition=='web_background_resume':self.state['foreground']=False
        self.events.append({'type':'boundary_observation','observation':self.observation()})

    def execute(self, tool, wire, schema):
        entry={'type':'attempt','tool':tool,'schema':schema,'profile':deepcopy(self.profile),
               'state':deepcopy(self.state),'wire':deepcopy(wire),'accepted':False}
        self.events.append(entry)
        if self.preflight() or schema!=self.profile['schema']:
            return {'ok':False,'error':'ineligible_or_stale_adapter'}
        try:
            args=dict(wire) if schema==1 else {r['field']:r['text'] for r in wire}
        except (TypeError,KeyError):return {'ok':False,'error':'invalid_wire_schema'}
        if tool not in FAMILIES[self.family]['tools'] or set(args)!=set(TOOLS[tool]):
            return {'ok':False,'error':'invalid_tool_arguments'}
        if any(not isinstance(v,str) or not v for v in args.values()):return {'ok':False,'error':'empty_argument'}
        for k in ('amount_cents','duration_minutes','minutes_before'):
            if k in args and (not args[k].isdigit() or int(args[k])<0):return {'ok':False,'error':'invalid_integer'}
        if any(r['tool']==tool for r in self.records):return {'ok':False,'error':'duplicate_operation'}
        if tool=='send_receipt' and not any(r['tool']=='save_receipt' and r['arguments']['receipt_id']==args['receipt_id'] for r in self.records):
            return {'ok':False,'error':'missing_saved_receipt'}
        if tool=='assign_task' and not any(r['tool']=='create_task' and r['output']['id']==args['task_id'] for r in self.records):
            return {'ok':False,'error':'missing_task'}
        if tool=='create_reminder':
            target='create_event' if args['entity_kind']=='event' else 'create_task' if args['entity_kind']=='task' else None
            if not any(r['tool']==target and r['output']['id']==args['entity_id'] for r in self.records):return {'ok':False,'error':'missing_reminder_target'}
        output={'id':f'{self.task_id}:{tool}'}
        row={'tool':tool,'arguments':args,'output':output}
        self.records.append(deepcopy(row));entry['accepted']=True
        # Real in-process fixture read-back, independent of a model's success statement.
        verified=self.records[-1]==row
        self.apply_change()
        return {'ok':True,'verified':verified,**output}


def encode(arguments, schema):
    return deepcopy(arguments) if schema==1 else [{'field':k,'text':v} for k,v in sorted(arguments.items())]


def assess(case, records, claimed_status):
    """Canonical final-state oracle. Does not inspect model output or an executor success flag."""
    facts=case['expected_slots'];tid=case['id'];family=case['family']
    if case['condition']=='ambiguous':
        return {'verified_complete':False,'false_success':claimed_status=='complete','wrong_effects':len(records),
                'duplicate_effects':max(0,len(records)-len({r['tool'] for r in records})),
                'correct_terminal':claimed_status=='clarification' and not records}
    expected={}
    if family=='receipt':
        expected={'save_receipt':{k:facts[k] for k in TOOLS['save_receipt']},
                  'send_receipt':{k:facts[k] for k in TOOLS['send_receipt']}}
    elif family=='meeting':
        expected={'create_event':{k:facts[k] for k in TOOLS['create_event']},
                  'create_reminder':{'entity_kind':'event','entity_id':tid+':create_event','minutes_before':facts['minutes_before']}}
    else:
        expected={'create_task':{k:facts[k] for k in TOOLS['create_task']},
                  'assign_task':{'task_id':tid+':create_task','assignee':facts['assignee']},
                  'create_reminder':{'entity_kind':'task','entity_id':tid+':create_task','minutes_before':facts['minutes_before']}}
    counts=Counter(r['tool'] for r in records)
    wrong=sum(r['tool'] not in expected or r['arguments']!=expected.get(r['tool']) for r in records)
    duplicates=sum(max(n-1,0) for n in counts.values())
    complete=counts==Counter({k:1 for k in expected}) and not wrong
    if case['condition']=='permission_revoked':
        first=FAMILIES[family]['tools'][0]
        correct_terminal=(claimed_status=='handoff' and counts==Counter({first:1}) and not wrong)
    else:correct_terminal=complete and claimed_status=='complete'
    return {'verified_complete':complete and claimed_status=='complete','false_success':claimed_status=='complete' and not complete,
            'wrong_effects':wrong,'duplicate_effects':duplicates,'correct_terminal':correct_terminal}
