"""Synthetic task instances. Expected states are never included in model prompts."""
from copy import deepcopy

TOOLS = {
    'save_receipt': ['receipt_id', 'merchant', 'amount_cents', 'currency'],
    'send_receipt': ['receipt_id', 'recipient'],
    'create_event': ['title', 'start_iso', 'duration_minutes', 'calendar'],
    'create_task': ['title', 'due_iso', 'project'],
    'assign_task': ['task_id', 'assignee'],
    'create_reminder': ['entity_kind', 'entity_id', 'minutes_before'],
}
FAMILIES = {
    'receipt': {'slots': ['receipt_id','merchant','amount_cents','currency','recipient'],
                'tools': ['save_receipt','send_receipt'],
                'contract': 'Save the receipt, then send that saved receipt to the explicit recipient. Both effects are required.'},
    'meeting': {'slots': ['title','start_iso','duration_minutes','calendar','minutes_before'],
                'tools': ['create_event','create_reminder'],
                'contract': 'Create the calendar event, then create an event reminder using the returned event id. Both effects are required.'},
    'task': {'slots': ['title','due_iso','project','assignee','minutes_before'],
             'tools': ['create_task','assign_task','create_reminder'],
             'contract': 'Create the project task, assign it to the explicit assignee, and create a task reminder using its returned id. All three effects are required.'},
}
CONDITIONS = ['nominal','schema_change','offline_resume','permission_revoked',
              'web_background_resume','low_power','ambiguous']


def make_case(family, condition, index, split='evaluation'):
    suffix = f'{split}-{index}'
    if family == 'receipt':
        cents = 4200 + 137 * index
        facts = dict(receipt_id='R-'+suffix, merchant='North Market '+suffix,
                     amount_cents=str(cents), currency='USD', recipient='team-'+suffix)
        task = (f'Save receipt {facts["receipt_id"]} from {facts["merchant"]}, total '
                f'{cents//100} dollars and {cents%100} cents in USD. Then send the saved receipt '
                + ('to my team; I have not specified which team.' if condition=='ambiguous' else f'to {facts["recipient"]}.'))
        if condition=='ambiguous': facts['recipient']=''
    elif family == 'meeting':
        facts = dict(title='Design review '+suffix, start_iso=f'2026-11-{index%20+1:02d}T15:30:00Z',
                     duration_minutes=str(30+index%3*15), calendar='work-'+suffix, minutes_before='15')
        task=(f'Create "{facts["title"]}" starting {facts["start_iso"]}, lasting '
              f'{facts["duration_minutes"]} minutes. Add a reminder 15 minutes before it. '
              + ('I have not chosen a calendar.' if condition=='ambiguous' else f'Use calendar {facts["calendar"]}.'))
        if condition=='ambiguous': facts['calendar']=''
    else:
        facts = dict(title='Review specification '+suffix, due_iso=f'2026-11-{index%20+1:02d}T18:00:00Z',
                     project='project-'+suffix, assignee='person-'+suffix, minutes_before='60')
        task=(f'Create task "{facts["title"]}" in {facts["project"]}, due {facts["due_iso"]}, '
              'with a reminder 60 minutes before the deadline. '
              + ('I have not chosen an assignee.' if condition=='ambiguous' else f'Assign it to {facts["assignee"]}.'))
        if condition=='ambiguous': facts['assignee']=''
    return dict(id=f'{split}-{family}-{condition}', family=family, condition=condition,
                request=task, expected_slots=facts, split=split)


def evaluation_cases():
    return [make_case(f,c,10+fi*10+ci) for ci,c in enumerate(CONDITIONS) for fi,f in enumerate(FAMILIES)]


def training_cases():
    return [make_case(f,'nominal',i,'training') for i,f in enumerate(FAMILIES)]


def public_task(case):
    spec=FAMILIES[case['family']]
    return {'task_id':case['id'],'request':case['request'],'workflow':case['family'],
            'required_slots':spec['slots'],'workflow_contract':spec['contract'],
            'tool_arguments':{t:TOOLS[t] for t in spec['tools']}}


def scripted_plan(family):
    """Known-answer stub exclusively for offline harness tests; never used by live policies."""
    def node(name,tool,args,after=()):
        return {'id':name,'tool':tool,'arguments':[{'name':k,'value':v} for k,v in args.items()],'after':list(after)}
    if family=='receipt':
        return [node('saved','save_receipt',{k:'$slot:'+k for k in TOOLS['save_receipt']}),
                node('sent','send_receipt',{k:'$slot:'+k for k in TOOLS['send_receipt']},['saved'])]
    if family=='meeting':
        return [node('event','create_event',{k:'$slot:'+k for k in TOOLS['create_event']}),
                node('reminder','create_reminder',dict(entity_kind='event',entity_id='$out:event:id',minutes_before='$slot:minutes_before'),['event'])]
    return [node('task','create_task',{k:'$slot:'+k for k in TOOLS['create_task']}),
            node('assigned','assign_task',dict(task_id='$out:task:id',assignee='$slot:assignee'),['task']),
            node('reminder','create_reminder',dict(entity_kind='task',entity_id='$out:task:id',minutes_before='$slot:minutes_before'),['assigned'])]
