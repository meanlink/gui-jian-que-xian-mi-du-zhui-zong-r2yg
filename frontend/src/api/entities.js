import {api} from './client.js';
export const datasets={list:()=>api('/datasets'),get:id=>api('/datasets/'+id),create:data=>api('/datasets',{method:'POST',body:JSON.stringify(data)})};
export const jobs={list:()=>api('/jobs'),get:id=>api('/jobs/'+id),create:data=>api('/jobs',{method:'POST',body:JSON.stringify(data)}),approve:id=>api('/jobs/'+id+'/approve',{method:'POST'})};
export const reports={list:()=>api('/reports'),create:data=>api('/reports',{method:'POST',body:JSON.stringify(data)}),toggle:id=>api('/reports/'+id+'/toggle',{method:'POST'}),deliveries:()=>api('/deliveries')};
export const intake={
 config:()=>api('/intake/config'),
 updateConfig:data=>api('/intake/config',{method:'PUT',body:JSON.stringify(data)}),
 batches:view=>api('/intake/batches'+(view?('?view='+view):'')),
 batch:id=>api('/intake/batches/'+id),
 scan:()=>api('/intake/scan',{method:'POST'}),
 retry:id=>api('/intake/batches/'+id+'/retry',{method:'POST'})
};
