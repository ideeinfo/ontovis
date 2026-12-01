import assert from 'node:assert/strict';
import test from 'node:test';
import {processingTaskLink} from '../src/ontobaseLinks.ts';

test('native processing links encode the exact project independently from the task and carry no credentials', () => {
  const projectCode='项目 / B&x=1+#', domain='drawing', task='848ebfe9-8e12-4b99-89d7-de4400084633';
  const link=new URL(processingTaskLink({ontobaseConnectionId:'ontobase-primary',projectCode,domain},task));
  assert.equal(link.origin,'https://demo.ontobase.ai');
  assert.equal(link.pathname,'/');
  assert.equal(link.search,'');
  const [route,args]=link.hash.split('?');
  assert.equal(route,'#/runs');
  assert.deepEqual(Object.fromEntries(new URLSearchParams(args)),{project:projectCode,domain,task});
});

test('a redacted task and a task from an unconfigured source do not offer a native link', () => {
  assert.equal(processingTaskLink(undefined,'unused'),undefined);
  assert.equal(processingTaskLink({ontobaseConnectionId:'another-source',projectCode:'P',domain:'photo'},'unused'),undefined);
});
