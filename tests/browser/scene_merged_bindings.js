async (page, facts) => {
  const button=(name,root=page)=>root.getByRole('button',{name,exact:true});
  const check=(value,message)=>{if (!value) throw Error(message);};
  const prepared=await page.request.post(facts.origin+'/test-scene-merged-bindings/prepare');
  check(prepared.ok(),'Could not prepare the isolated merged scene');
  const scene=await prepared.json();
  await page.goto(facts.origin);
  await button('登录').click();
  const login=page.getByRole('dialog',{name:'登录 ONTOVis'});
  await login.getByLabel('用户名').fill('writer');
  await login.getByLabel('密码').fill('synthetic-only');
  await button('登录',login).click();
  await page.getByRole('button',{name:/^Q-24 合成项目 /}).click();
  await button('进入项目').click();
  await button('场景与可视化').click();
  await page.getByTestId('scene-card-'+scene.sceneId).dblclick();
  const trigger=button('核对关联设备');
  await trigger.click();
  const modal=page.getByRole('dialog',{name:'核对关联设备'});
  await modal.getByText('原设备 · 原辅助控制柜',{exact:true}).waitFor();
  const target=button('查看合并后设备 · 辅助控制单元',modal);
  await target.click();
  await modal.getByRole('heading',{name:'辅助控制单元'}).waitFor();
  await modal.getByText('+AC1',{exact:true}).waitFor();
  await button('返回关联设备',modal).click();
  await target.waitFor();
  await page.keyboard.press('Escape');
  await modal.waitFor({state:'hidden'});
  check(await trigger.evaluate(element=>element===document.activeElement),'Review focus did not return');
  await trigger.click();
  await target.waitFor();
  await page.request.post(facts.origin+'/test-model-info/project-denied');
  try {
    const [response]=await Promise.all([
      page.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/scenes/merged-bindings')),
      target.click()
    ]);
    check(response.status()===403,'The source did not revoke the review');
    await target.waitFor({state:'hidden'});
    check(!await page.getByRole('heading',{name:'辅助控制单元'}).count(),'Revoked equipment details remain visible');
    return {fixedScene:scene.sceneRevision,sourcePair:true,currentDesignation:true,returnedFocus:true,revokedStatus:403};
  } finally {
    await page.request.post(facts.origin+'/test-model-info/restore');
  }
}
