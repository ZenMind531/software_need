import base64
import json
import os
import time
import requests
from pydantic import Field
from backend.shared.platform import Schema, Text, Id, Problem, load, uid, read_file, append_event


class Evidence(Schema):
    evidence_id: Id
    source_id: Id
    source_version: Id
    locator: Text
    quote: Text
    score: float = Field(ge=0,le=1)


class ModelIn(Schema):
    task_id: Id
    agent: Text
    prompt: Text
    evidence: list[Evidence] = Field(default_factory=list)
    file_ids: list[Id] = Field(default_factory=list)


def invoke(payload):
    data = ModelIn.model_validate(payload).model_dump()
    state = load(data['task_id'])['state']
    mode = os.getenv('MODEL_MODE','mock')
    model = 'mock' if mode == 'mock' else os.getenv('MODEL_NAME','')
    rid = uid('Q')
    start = time.monotonic()
    event = dict(request_id=rid,task_id=state['task_id'],step=state.get('next_step','verify'),
                 agent=data['agent'],tool='model.invoke',model=model or 'unconfigured',
                 endpoint='/api/v1/model/invoke',input=data,
                 evidence_ids=[e['evidence_id'] for e in data['evidence']])
    try:
        files = [read_file(fid) for fid in data['file_ids']]
        if mode == 'mock':
            content = '【mock】已收到请求，证据数 ' + str(len(data['evidence']))
        else:
            url = os.getenv('MODEL_URL','')
            key = os.getenv('MODEL_KEY')
            if mode != 'live' or not url.startswith('https://') or not key or not model:
                raise Problem(503,'请检查模型配置',rid)
            parts = [{'type':'text','text': data['prompt']+'\n证据：'+json.dumps(data['evidence'],ensure_ascii=False)}]
            for _,mime,blob in files:
                if mime not in ('image/png','image/jpeg','image/webp'):
                    raise Problem(400,'模型附件仅支持 PNG/JPEG/WebP',rid)
                src = 'data:'+mime+';base64,'+base64.b64encode(blob).decode()
                parts.append({'type':'image_url','image_url':{'url':src}})
            response = requests.post(url,headers={'Authorization':'Bearer '+key},timeout=(5,60),
                                     allow_redirects=False,json={'model':model,'messages':[
                                         {'role':'user','content':parts}]})
            if response.status_code != 200:
                raise Problem(503,f'模型服务返回 HTTP {response.status_code}',rid)
            content = response.json()['choices'][0]['message']['content']
            if not isinstance(content,str):
                raise ValueError()
        result = dict(request_id=rid,mode=mode,model=model,content=content,
                      elapsed_ms=int((time.monotonic()-start)*1000))
    except (Problem,requests.RequestException,ValueError,KeyError,IndexError,TypeError) as exc:
        error = exc if isinstance(exc,Problem) else Problem(503,'模型连接失败或响应格式异常',rid)
        error.request_id = rid
        append_event(dict(event,status='error',output={'error':str(error),'mode':mode},
                          elapsed_ms=int((time.monotonic()-start)*1000)))
        raise error from None
    append_event(dict(event,status='ok',output=result,elapsed_ms=result['elapsed_ms']))
    return result
