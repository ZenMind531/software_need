"""只在显式演示环境挂载，不写入真实审核基线。"""
from fastapi import APIRouter
from backend.shared.platform import Problem, STEPS, load, save, append_event, Source

router = APIRouter()


@router.post('/tasks/{task_id}/commands')
def command(task_id: str, cmd: dict):
    task = load(task_id)
    state = task['state']
    rev = state['revision']
    action = cmd.get('action')
    step = state.get('next_step')
    allowed = {'ready':['step','run','fail_demo'],'needs_answer':['answer'],
               'needs_review':['approve','reject'],'failed':['retry'],'needs_evidence':['supplement']}
    if cmd.get('revision') != rev or action not in allowed.get(state['status'],[]):
        raise Problem(409,'状态已变更，请刷新')
    if action == 'step' and cmd.get('step') != step:
        raise Problem(409,'请按当前步骤执行')
    logs = []
    def record(status, message):
        logs.append(dict(task_id=task_id,step=step,tool='mock.'+action,agent='mock',
                         endpoint='/api/v1/tasks/'+task_id+'/commands',elapsed_ms=0,
                         status=status,input=cmd,output={'mode':'mock','message':message},branch=message))
    state.pop('pending',None)
    if action == 'fail_demo':
        state.update(status='failed',pending='模拟依赖超时，重试后从当前步骤继续')
        record('error',state['pending'])
    elif action in ('step','run'):
        while True:
            if step == 'retrieve' and not any(s.get('text') for s in task['input']['sources']):
                state.update(status='needs_evidence',pending='模拟检索缺少文字，请补充原文')
            elif step == 'analyze':
                state.update(status='needs_answer',issue_id='I01',pending=task['input']['question'])
            elif step == 'review':
                state.update(status='needs_review',pending='模拟审核，请确认本次范围或填写退回原因')
            elif step == 'verify':
                state.pop('next_step')
                state.update(status='complete')
            else:
                state.update(next_step=STEPS[STEPS.index(step)+1])
            record('paused' if 'pending' in state else 'ok',state.get('pending','模拟步骤完成'))
            if action == 'step' or state['status'] != 'ready':
                break
            step = state['next_step']
    else:
        if action in ('approve','reject') and not str(cmd.get('reviewer') or '').strip():
            raise Problem(422,'请填写审核人')
        if action in ('answer','reject') and not str(cmd.get('text') or '').strip():
            raise Problem(422,'请填写说明')
        if action == 'answer':
            if cmd.get('issue_id') != state.get('issue_id'):
                raise Problem(409,'问题编号不匹配')
            state.pop('issue_id')
            state.update(next_step='plan')
        elif action == 'supplement':
            source = Source.model_validate(cmd.get('source'))
            task['input']['sources'].append(source.model_dump(mode='json',exclude_none=True))
            state.update(next_step='index')
        elif action in ('approve','reject'):
            state.update(next_step='verify' if action=='approve' else 'extract')
        state.update(status='ready')
        record('ok','模拟操作已记录')
    updated = save(task,rev)
    for log in logs:
        append_event(log)
    return updated
