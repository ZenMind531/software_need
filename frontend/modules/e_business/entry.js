// 同一任务刷新时保留表单和回执。切换任务时销毁旧页面，避免串批。
window.addEventListener('reqmind:task', async ({detail}) => {
  const root = document.getElementById('extensions');
  const id = detail?.state?.task_id;
  if (!root || !id) return;
  let panel = root.querySelector('#e-business');
  if (!panel) {
    panel = document.createElement('div');
    panel.id = 'e-business';
    panel.style.margin = '12px 0';
    root.append(panel);
  }
  if (panel.dataset.task === id) return;
  panel.dataset.task = id;
  panel.querySelector('dialog')?.close();
  panel.textContent = '正在连接 E 模块…';
  try {
    const res = await fetch('/api/v1/business/local/config');
    if (!res.ok || !(await res.json()).mounted) throw Error();
    if (panel.dataset.task !== id) return;
    const open = document.createElement('button');
    open.textContent = 'E　商品文案与图片处理';
    const dialog = document.createElement('dialog');
    dialog.style.cssText = 'width:min(1240px,94vw);max-width:94vw;padding:12px';
    const close = document.createElement('button');
    close.textContent = '返回工作台';
    close.onclick = () => dialog.close();
    const frame = document.createElement('iframe');
    frame.title = '商品内容工作台';
    frame.style.cssText = 'width:100%;height:78vh;border:0;display:block;margin-top:8px';
    open.onclick = () => {
      if (!frame.hasAttribute('src')) {
        frame.src = '/ui/modules/e_business/index.html?task=' + encodeURIComponent(id);
      }
      dialog.showModal();
    };
    dialog.append(close,frame);
    panel.replaceChildren(open,dialog);
  } catch {
    if (panel.dataset.task !== id) return;
    panel.textContent = 'E 后端尚未加载。请在 REQ_ROUTERS 中加入 backend.modules.e_business.app 并重启平台。';
    delete panel.dataset.task;
  }
});
