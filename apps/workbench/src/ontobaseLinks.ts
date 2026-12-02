const configuredOrigin = import.meta.env?.VITE_ONTOBASE_WEB_ORIGIN || 'https://demo.ontobase.ai';
const source = URL.canParse(configuredOrigin) ? new URL(configuredOrigin) : null;
export const ontobaseWebOrigin = source && ['http:', 'https:'].includes(source.protocol)
  && !source.username && !source.password ? source.origin : undefined;
const webConnectionId = import.meta.env?.VITE_ONTOBASE_CONNECTION_ID || 'ontobase-primary';

export type NativeProcessingTarget = {ontobaseConnectionId:string; projectCode:string; domain:string};

export function processingTaskLink(target:NativeProcessingTarget|undefined, task:string) {
  if (!ontobaseWebOrigin || !target || target.ontobaseConnectionId !== webConnectionId) return undefined;
  const query = new URLSearchParams({project:target.projectCode, domain:target.domain, task});
  return new URL('/#/runs?' + query, ontobaseWebOrigin).href;
}
