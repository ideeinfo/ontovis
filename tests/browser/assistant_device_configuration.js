async (page, facts) => {
  const button=(name,root=page)=>root.getByRole('button',{name,exact:true});
  const check=(value,message)=>{if(!value) throw Error(message);};
  await button('分析画布').click();
  const title=page.getByRole('textbox',{name:'分析名称',exact:true});
  await title.waitFor();
  if(await title.inputValue()!==facts.title) await page.locator('.ad-list-items .ov-list-main').filter({hasText:facts.title}).click();
  const assistant=page.locator('.ad-assistant .as-panel');
  if(!await assistant.isVisible()) await button('分析助手').click();
  const prompt=assistant.getByRole('textbox',{name:'向分析助手提问',exact:true});
  await prompt.fill('查看设备配置');
  await prompt.press('Enter');

  const rows=assistant.locator('.as-project-results').last().locator('article').filter({
    has:page.getByText('同名循环泵',{exact:true})
  });
  const north=rows.filter({hasText:'北侧泵房'}), south=rows.filter({hasText:'南侧泵房'});
  await north.getByText('安装设备 · 北侧泵房 · =UNIT+P01',{exact:true}).waitFor();
  await south.getByText('安装设备 · 南侧泵房',{exact:true}).waitFor();
  const expected=facts.deviceConfiguration;
  const labels=(await rows.allTextContents()).join(' ');
  check(await rows.count()===2&&!labels.includes(expected.entityUid)&&!labels.includes(expected.otherUid),
    'Same-name equipment did not retain two distinct human-readable labels');
  check(!await button('查看设备配置',south).count(),'Unconfigured equipment showed a configuration action');
  const [response]=await Promise.all([
    page.waitForResponse(r=>new URL(r.url()).pathname==='/api/workbench/equipment/configurations/detail'),
    button('查看设备配置',north).click()
  ]);
  const request=response.request().postDataJSON();
  const detail=await response.json();
  check(response.ok()&&request.configurationId===expected.configurationId&&request.configurationRevision===expected.configurationRevision
    &&request.device?.entityUid===expected.entityUid&&request.device?.entityRevision===expected.entityRevision
    &&detail.configurationRevision===expected.configurationRevision&&detail.current,
    'The detail request or its response did not match the selected equipment and configuration');
  const modal=page.getByRole('dialog',{name:'设备采用配置'});
  await modal.getByRole('heading',{name:'固定模型与构件映射'}).waitFor();
  await page.keyboard.press('Escape');
  await modal.waitFor({state:'hidden'});
  await button('查看设备配置',north).waitFor();
  return {sameNameDevices:2,designationVisible:true,exactDeviceAndRevision:true,unconfiguredDevice:true};
}
