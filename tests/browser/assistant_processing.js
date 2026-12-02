async (page, facts, phase) => {
  const button = (name,root=page) => root.getByRole('button',{name,exact:true});
  const modal = page.getByRole('dialog',{name:'资料处理任务',exact:true});
  const detail = page.getByRole('dialog',{name:'任务最新状态',exact:true});
  const check = (value,message) => { if(!value) throw Error(message); };
  const read = async(control,field,status=200) => {
    const [response] = await Promise.all([
      page.waitForResponse(res => new URL(res.url()).pathname === '/api/workbench/assistant/task-page'
        && !!res.request().postDataJSON()?.[field]), control.click()
    ]);
    check(response.status()===status,'Unexpected source read status '+response.status());
    return response.json();
  };
  if(phase==='revoke'){
    await read(button('搜索',modal),'processingTasks',403);
    await modal.getByRole('alert').waitFor();
    check(!await modal.locator('.as-processing-row').count(),'Removed access left live tasks visible');
    return {revokedStatus:403};
  }
  const assistant=page.locator('.ad-assistant .as-panel');
  const open=button('浏览处理任务',assistant).last();
  if(phase==='ask'){
    await button('分析画布').click();
    const title=page.getByRole('textbox',{name:'分析名称',exact:true});
    await title.waitFor();
    if(await title.inputValue()!==facts.title) await page.locator('.ad-list button').filter({hasText:facts.title}).first().click();
    if(!await assistant.isVisible()) await button('分析助手').click();
    const prompt=assistant.getByRole('textbox',{name:'向分析助手提问',exact:true});
    await prompt.fill('查询本项目资料处理任务');
    await prompt.press('Enter');
    await open.waitFor({timeout:45000});
    return {ready:true};
  }
  await open.waitFor({timeout:45000});
  await read(open,'processingTasks');
  await modal.getByText('验收工艺文件 01',{exact:true}).waitFor();
  const next=await read(button('下一页',modal),'processingTasks');
  check(next.cursor===6,'Page two did not advance to the seventh task');
  const updated=await read(button('查看最新状态 · 验收工艺文件 07',modal),'processingTask');
  await detail.getByText('处理已完成 · 结果待复核 · 4/4',{exact:true}).waitFor();
  check(updated.state==='completed'&&updated.resultState==='pending_review','Task and result states were conflated');
  check(!(await detail.innerText()).includes(updated.identifier),'Raw task ID shown in the dialog');
  const native=detail.getByRole('link',{name:'在 OntoBase 处理中心打开',exact:true});
  await native.waitFor();
  const address=new URL(await native.getAttribute('href'));
  const [tab,args]=address.hash.split('?');
  const target=new URLSearchParams(args);
  check(address.origin===new URL(facts.processingWebOrigin).origin&&tab==='#/runs'&&target.size===3&&
    target.get('project')===facts.projectCode&&target.get('domain')===updated.processingKind&&target.get('task')===updated.identifier,
    'Native link did not select the authorized project and exact task');
  check(await native.getAttribute('target')==='_blank'&&(await native.getAttribute('rel')).includes('noreferrer'),'Native task should open separately');
  await read(button('返回任务列表',detail),'processingTasks');
  await modal.getByText('第 2 页',{exact:true}).waitFor();
  const restricted=await read(button('查看最新状态 · 资料处理任务',modal),'processingTask');
  await detail.getByText('资料处理任务',{exact:true}).waitFor();
  check(!restricted.processingTarget&&!await detail.getByRole('link').count(),'A redacted task retained its native target');
  await read(button('返回任务列表',detail),'processingTasks');
  await read(button('上一页',modal),'processingTasks');
  await modal.getByLabel('资料名称').fill('不存在的验收资料');
  await read(button('搜索',modal),'processingTasks');
  await modal.getByText('本页没有可查看的匹配任务。',{exact:true}).waitFor();
  await modal.getByLabel('资料名称').fill('文件 13');
  await read(button('搜索',modal),'processingTasks');
  await modal.getByText('验收工艺文件 13',{exact:true}).waitFor();
  check(await button('下一页',modal).isDisabled(),'Final filtered page offered further results');
  await modal.press('Escape');
  await modal.waitFor({state:'hidden'});
  await open.and(page.locator(':focus')).waitFor({timeout:5000});
  const prompt=assistant.getByRole('textbox',{name:'向分析助手提问',exact:true});
  await prompt.fill('继续查看当前设备的资料');
  check(await button('发送',assistant).isEnabled(),'A completed follow-up left the next question locked');
  await prompt.clear();
  await read(open,'processingTasks');
  return {pageTwo:true,currentStatus:updated.state,reviewStatus:updated.resultState,exactNativeTarget:true,nativeOrigin:address.origin,restrictedLinkHidden:true,search:true,focusRestored:true,followUpEnabled:true};
}
