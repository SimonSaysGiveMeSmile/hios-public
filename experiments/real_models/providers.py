"""Direct, bounded API adapters. Requests contain synthetic fixtures only; headers are never logged."""
import hashlib
import json
import math
import os
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPRedirectHandler
from configure import get_key, saved_endpoint, OFFICIAL_BASES


class BudgetExceeded(RuntimeError): pass
class ProviderError(RuntimeError): pass


def append_json(path, row):
    with Path(path).open('a') as f:
        f.write(json.dumps(row,sort_keys=True,allow_nan=False)+'\n');f.flush();os.fsync(f.fileno())


class Ledger:
    def __init__(self,path,limit,max_calls=500):
        if not math.isfinite(limit) or limit<=0:raise ValueError('Budget must be positive and finite')
        self.path=Path(path);self.limit=limit;self.spent=0.;self.reserved={};self.calls=0;self.max_calls=max_calls
        self.path.touch(exist_ok=False)
        append_json(self.path,{'type':'budget','limit_usd':limit,'max_generation_calls':max_calls})

    def reserve(self,amount,context):
        if not math.isfinite(amount) or amount<=0:raise ValueError('Invalid reservation')
        if self.calls>=self.max_calls or self.spent+sum(self.reserved.values())+amount>self.limit+1e-12:
            raise BudgetExceeded('Pilot budget or generation-call limit reached')
        identifier=f'call-{self.calls+1:05d}'
        self.calls+=1;self.reserved[identifier]=amount
        append_json(self.path,{'type':'reservation','id':identifier,'usd':amount,'context':context})
        return identifier

    def settle(self,identifier,amount):
        previous=self.reserved[identifier]
        if not math.isfinite(amount) or amount<0:raise ValueError('Invalid settlement')
        del self.reserved[identifier];self.spent+=amount
        append_json(self.path,{'type':'settlement','id':identifier,'usd':amount,'over_reservation':amount>previous+1e-12})
        if amount>previous+1e-12:raise BudgetExceeded('Provider usage exceeded reserved bound; stopped')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None


def post_json(url,headers,body,timeout=90):
    request=Request(url,data=json.dumps(body,allow_nan=False).encode(),headers={**headers,'Content-Type':'application/json'},method='POST')
    try:
        with build_opener(NoRedirect).open(request,timeout=timeout) as response:
            data=json.loads(response.read());rid=response.headers.get('x-request-id') or response.headers.get('request-id')
            if not isinstance(data,dict):raise ValueError('Expected object')
            return data,rid
    except HTTPError as exc:
        # Never echo provider error bodies or request headers, which could contain credentials.
        raise ProviderError(f'Provider HTTP {exc.code}; inspect account access, rate limits, model and schema configuration') from None
    except (URLError,TimeoutError,OSError,ValueError):
        raise ProviderError('Provider connection, timeout or response-format failure; automatic retries disabled') from None


def normalize_usage(provider,usage):
    if not isinstance(usage,dict):raise ProviderError('Provider did not return usage; reservation retained')
    def integer(name,default=None):
        value=usage.get(name,default)
        if type(value) is not int or value<0:raise ProviderError('Invalid or absent provider token count')
        return value
    if 'prompt_tokens' in usage:
        inp=integer('prompt_tokens');out=integer('completion_tokens')
        detail=usage.get('prompt_tokens_details') or {}
        return {'input_tokens':inp,'output_tokens':out,'cached_input_tokens':detail.get('cached_tokens',0),
                'cache_creation_input_tokens':detail.get('cache_creation_tokens',0),
                'reasoning_tokens':(usage.get('completion_tokens_details') or {}).get('reasoning_tokens')}
    inp=integer('input_tokens');out=integer('output_tokens')
    if provider=='anthropic':
        cached=integer('cache_read_input_tokens',0);created=integer('cache_creation_input_tokens',0)
        total=inp+cached+created
        reasoning=None
    else:
        detail=usage.get('input_tokens_details') or {}
        cached=detail.get('cached_tokens',0)
        # OpenAI input_tokens is the total; cached tokens are a subset, not an addend.
        total=inp;created=detail.get('cache_creation_tokens',detail.get('cache_write_tokens',0))
        reasoning=(usage.get('output_tokens_details') or {}).get('reasoning_tokens')
    return {'input_tokens':total,'output_tokens':out,'cached_input_tokens':cached,
            'cache_creation_input_tokens':created,'reasoning_tokens':reasoning}


def response_text(provider,response):
    if 'choices' in response:
        return ((response.get('choices') or [{}])[0].get('message') or {}).get('content') or ''
    if provider=='openai':
        return ''.join(c.get('text','') for item in response.get('output',[]) if item.get('type')=='message'
                       for c in item.get('content',[]) if c.get('type')=='output_text')
    return ''.join(c.get('text','') for c in response.get('content',[]) if c.get('type')=='text')


class APIModel:
    def __init__(self,config,ledger,log_path,max_output=4096,max_input=16000,transport=post_json):
        self.config=config;self.provider=config['provider'];self.model=config['model'];self.ledger=ledger
        self.log_path=Path(log_path);self.max_output=max_output;self.max_input=max_input;self.transport=transport
        self.base=config.get('base_url') or saved_endpoint(self.provider)
        if not self.base:raise ProviderError('Gateway API base URL is pending; no key will be sent until it is confirmed')
        try:self.key=get_key(self.provider,self.base)
        except RuntimeError as exc:raise ProviderError(str(exc)) from None
        if not self.key:raise ProviderError(self.provider+' key is not configured; run configure.py')
        self.transport_kind=config.get('transport','responses' if self.provider=='openai' else 'anthropic')
        self.headers={'Authorization':'Bearer '+self.key}
        if self.transport_kind=='anthropic':self.headers['anthropic-version']=config['api_version']
        self.calls=[]

    def build_requests(self,instructions,prompt,schema):
        text=json.dumps(prompt,sort_keys=True,ensure_ascii=False)
        if self.transport_kind=='chat_completions':
            request={'model':self.model,'messages':[{'role':'system','content':instructions},{'role':'user','content':text}],
                     'max_completion_tokens':self.max_output,'stream':False,
                     'response_format':{'type':'json_schema','json_schema':{'name':'hios_plan','strict':True,'schema':schema}}}
            if self.provider=='openai':request['reasoning_effort']=self.config['effort']
            return None,'/chat/completions',None,request
        if self.transport_kind=='responses':
            count={'model':self.model,'instructions':instructions,'input':[{'role':'user','content':text}],
                   'text':{'format':{'type':'json_schema','name':'hios_plan','strict':True,'schema':schema}}}
            generation={**count,'store':False,'max_output_tokens':self.max_output,
                        'reasoning':{'effort':self.config['effort']},'service_tier':'default'}
            return '/responses/input_tokens','/responses',count,generation
        count={'model':self.model,'system':instructions,'messages':[{'role':'user','content':text}],
               'output_config':{'format':{'type':'json_schema','schema':schema},'effort':self.config['effort']}}
        generation={**count,'max_tokens':self.max_output,'service_tier':'standard_only'}
        return '/messages/count_tokens','/messages',count,generation

    def call(self,mode,prompt,schema,instructions,context):
        count_path,path,count,request=self.build_requests(instructions,prompt,schema)
        started=time.perf_counter()
        if count_path is None or self.config.get('token_preflight')=='utf8_reservation':
            # Gateways may omit counting endpoints. This is a conservative reservation heuristic,
            # never a measured token count; actual returned usage remains mandatory.
            input_estimate=None;count_request_id=None
            guarded_input=len(json.dumps(request,ensure_ascii=False).encode())+4096
            preflight_method='utf8_bytes_plus4096_reservation_heuristic'
        else:
            counted,count_request_id=self.transport(self.base+count_path,self.headers,count)
            input_estimate=counted.get('input_tokens')
            if type(input_estimate) is not int or input_estimate<0:raise ProviderError('Token preflight count is missing')
            guarded_input=math.ceil(input_estimate*1.25)+1024
            preflight_method='provider_token_count_with_headroom'
        if guarded_input>self.max_input:raise BudgetExceeded('Input-token ceiling would be exceeded')
        reserve=(guarded_input*self.config['input_upper_per_million']+self.max_output*self.config['output_per_million'])/1e6
        identifier=self.ledger.reserve(reserve,context)
        api_start=time.perf_counter()
        record={'id':identifier,'provider':self.provider,'requested_model':self.model,'mode':mode,'context':context,
                'api_base_url':self.base,'transport':self.transport_kind,'preflight_method':preflight_method,
                'request':request,'request_sha256':hashlib.sha256(json.dumps(request,sort_keys=True).encode()).hexdigest(),
                'token_count_request_id':count_request_id,'preflight_input_tokens':input_estimate,'reserved_usd':reserve,
                'generation_started_unix':time.time(),'execution_mode':'live_api'}
        try:
            response,rid=self.transport(self.base+path,self.headers,request)
            if not isinstance(response,dict):raise ProviderError('Provider returned a non-object response')
            record.update(response_id=response.get('id'),request_id=rid,returned_model=response.get('model'),
                          api_latency_seconds=time.perf_counter()-api_start,call_wall_seconds=time.perf_counter()-started,
                          stop_reason=(response.get('choices') or [{}])[0].get('finish_reason',response.get('stop_reason',response.get('status'))),raw_usage=response.get('usage'),
                          response_text=response_text(self.provider,response))
            usage=normalize_usage(self.provider,response.get('usage'));record.update(usage)
            cost=(usage['input_tokens']*self.config['input_upper_per_million']+usage['output_tokens']*self.config['output_per_million'])/1e6
            record['cost_upper_usd']=cost
            self.ledger.settle(identifier,cost)
            if response.get('model')!=self.model:
                # Pin the requested identifier and retain actual returned identity for later review.
                record['model_identity_differs']=True
            completed=(response.get('choices') or [{}])[0].get('finish_reason')=='stop' if self.transport_kind=='chat_completions' else response.get('status')=='completed' if self.transport_kind=='responses' else response.get('stop_reason')=='end_turn'
            if not completed:
                record['error']='incomplete_or_refused_response';result=None
            else:
                try:result=json.loads(record['response_text'])
                except (ValueError,TypeError):record['error']='invalid_json';result=None
        except (ProviderError,BudgetExceeded) as exc:
            record.update(error=str(exc),api_latency_seconds=time.perf_counter()-api_start,call_wall_seconds=time.perf_counter()-started)
            self.calls.append(record);append_json(self.log_path,record)
            raise
        self.calls.append(record);append_json(self.log_path,record)
        return result
