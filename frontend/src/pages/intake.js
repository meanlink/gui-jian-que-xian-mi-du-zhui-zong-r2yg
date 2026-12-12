import {intake} from '../api/entities.js';
import {session} from '../stores/session.js';
import {heading} from '../components/common/shell.js';
import {esc,date,notify} from '../utils/dom.js';
import {IntakeStatus,IntakeFileStatus} from '../constants/enums.js';
import {submit} from '../hooks/forms.js';

const VIEWS=[['waiting','待齐'],['quarantined','隔离'],['archiving','归档中'],['completed','完成'],['rejected','拒收']];
const isAdmin=()=>session.user.role==='admin';
const badge=v=>'<span class="status intake-'+esc(v)+'">'+esc(IntakeStatus[v]||v)+'</span>';

export async function intakePage(){
 const [cfg,data]=await Promise.all([intake.config(),intake.batches()]);
 const counts=data.counts;
 const tabs=VIEWS.map(([key,label])=>'<button class="tab" data-view="'+key+'"><span>'+label+'</span><strong>'+(counts[key]||0)+'</strong></button>').join('');
 return heading('06 / AUTO INTAKE','交换目录自动接入','以交接单号关联清单与缺陷文件，收齐并通过点数、指纹核准后才建批；坏件隔离保留原件，回执在批次入库与归档均就绪后生成。',
   '<button class="button" id="refresh-intake">刷新 ↻</button>')+
 '<div class="intake-layout"><section class="panel"><div class="section-title"><h2>接入配置</h2><span>'+(cfg.enabled?'运行中':'已停用')+'</span></div>'+
 '<form id="intake-config-form">'+
 ['exchange_dir','staging_dir','quarantine_dir','archive_dir','receipt_dir'].map(k=>
  '<label>'+{exchange_dir:'交换目录（轨检车投递）',staging_dir:'内部暂存目录',quarantine_dir:'坏件隔离目录',archive_dir:'原件归档目录',receipt_dir:'回执目录'}[k]+
  '<input name="'+k+'" value="'+esc(cfg[k])+'" required '+(isAdmin()?'':'disabled')+'></label>').join('')+
 '<div class="parameter-grid"><label>扫描间隔（秒）<input type="number" name="scan_interval" min="2" max="3600" value="'+cfg.scan_interval+'" '+(isAdmin()?'':'disabled')+'></label>'+
 '<label>接入开关<select name="enabled" '+(isAdmin()?'':'disabled')+'><option value="true"'+(cfg.enabled?' selected':'')+'>启用</option><option value="false"'+(!cfg.enabled?' selected':'')+'>停用</option></select></label></div>'+
 '<button type="submit" class="primary" '+(isAdmin()?'':'disabled')+'>保存配置</button> '+
 '<button type="button" class="button" id="scan-now" '+(isAdmin()?'':'disabled')+'>立即扫描一次</button>'+
 '<p class="hint">系统只读取交换目录并复制原件，不会自动删除；交接方凭回执清理原件。多个接入进程并发扫描时，同一交接单只接收一次。</p></form></section>'+
 '<section class="panel"><div class="section-title"><h2>接入批次</h2><span>按交接单号追踪</span></div>'+
 '<div class="intake-tabs">'+tabs+'</div><div id="intake-list"><p class="empty">选择上方视图查看交接单。</p></div>'+
 '<div id="intake-detail"></div></section></div>';
}

function batchTable(items){
 if(!items.length)return '<p class="empty">该视图下暂无交接单。</p>';
 const cols=[['handover_id','交接单号'],['status','状态'],['expected_files','清单文件'],['received_files','已到文件'],['expected_records','记录点'],['dataset_id','批次'],['updated_at','最近更新']];
 return '<div class="table-wrap"><table><thead><tr>'+cols.map(c=>'<th>'+c[1]+'</th>').join('')+'<th>操作</th></tr></thead><tbody>'+
  items.map(b=>'<tr data-batch="'+b.id+'" style="cursor:pointer"><td><strong>'+esc(b.handover_id)+'</strong>'+(b.reason?'<p class="cell-warn">'+esc(b.reason)+'</p>':'')+'</td><td>'+badge(b.status)+'</td><td>'+(b.expected_files||'—')+'</td><td>'+b.received_files+'</td><td>'+(b.expected_records||'—')+'</td><td>'+(b.dataset_id?('#'+b.dataset_id):'—')+'</td><td>'+date(b.updated_at)+'</td><td>'+(b.status==='quarantined'&&isAdmin()?'<button class="button small" data-retry="'+b.id+'">重新等待</button>':'<button class="text-button" data-open="'+b.id+'">详情</button>')+'</td></tr>').join('')+
  '</tbody></table></div>';
}

async function loadView(view){
 const data=await intake.batches(view);
 document.querySelector('#intake-list').innerHTML=batchTable(data.items);
 document.querySelectorAll('.tab').forEach(t=>t.classList.toggle('active',t.dataset.view===view));
 bindRows();
}

function bindRows(){
 document.querySelectorAll('[data-open]').forEach(b=>b.onclick=e=>{e.stopPropagation();openDetail(b.dataset.open);});
 document.querySelectorAll('tr[data-batch]').forEach(tr=>tr.onclick=()=>openDetail(tr.dataset.batch));
 document.querySelectorAll('[data-retry]').forEach(b=>b.onclick=async e=>{e.stopPropagation();try{await intake.retry(b.dataset.retry);notify('已重置为待齐，下一轮扫描重新接收');await loadView('quarantined');}catch(err){notify(err.message,true);}});
}

async function openDetail(id){
 const d=await intake.batch(id);
 const files=d.files.length?('<div class="table-wrap"><table><thead><tr><th>文件</th><th>角色</th><th>状态</th><th>SHA256</th><th>保存位置</th></tr></thead><tbody>'+
  d.files.map(f=>'<tr><td>'+esc(f.original_name)+(f.detail?'<p class="cell-warn">'+esc(f.detail)+'</p>':'')+'</td><td>'+(f.role==='manifest'?'清单':'缺陷')+'</td><td>'+esc(IntakeFileStatus[f.status]||f.status)+'</td><td><small>'+esc((f.checksum||'—').slice(0,24))+'…</small></td><td><small>'+esc(f.stored_path||'—')+'</small></td></tr>').join('')+'</tbody></table></div>'):'<p class="empty">尚无文件登记。</p>';
 document.querySelector('#intake-detail').innerHTML=
  '<div class="detail-sheet"><div class="section-title"><h2>交接单 '+esc(d.handover_id)+'</h2>'+badge(d.status)+'</div>'+
  '<div class="detail-meta"><span>清单指纹<br><small>'+esc((d.manifest_checksum||'—').slice(0,32))+'…</small></span>'+
  '<span>数据批次<br><strong>'+(d.dataset?('#'+d.dataset.id+' '+esc(d.dataset.name)):'未建批')+'</strong></span>'+
  '<span>回执<br><small>'+esc(d.receipt_path||'未生成')+'</small></span>'+
  '<span>尝试次数<br><strong>'+d.attempts+'</strong></span></div>'+files+
  (d.reason?'<p class="warning">'+esc(d.reason)+'</p>':'')+
  (d.status==='quarantined'&&isAdmin()?'<button class="button small" data-retry="'+d.id+'">替换原件后重新等待</button>':'')+
  '<button class="text-button" id="close-detail">收起详情</button></div>';
 const close=document.querySelector('#close-detail');if(close)close.onclick=()=>{document.querySelector('#intake-detail').innerHTML='';};
 const retry=document.querySelector('#intake-detail [data-retry]');if(retry)retry.onclick=async()=>{try{await intake.retry(retry.dataset.retry);notify('已重置为待齐');await loadView('quarantined');document.querySelector('#intake-detail').innerHTML='';}catch(err){notify(err.message,true);}};
}

export function bindIntake(refresh){
 document.querySelector('#refresh-intake').onclick=refresh;
 document.querySelectorAll('.tab').forEach(t=>t.onclick=()=>loadView(t.dataset.view).catch(e=>notify(e.message,true)));
 submit(document.querySelector('#intake-config-form'),async f=>{
  await intake.updateConfig({exchange_dir:f.get('exchange_dir'),staging_dir:f.get('staging_dir'),quarantine_dir:f.get('quarantine_dir'),archive_dir:f.get('archive_dir'),receipt_dir:f.get('receipt_dir'),scan_interval:Number(f.get('scan_interval')),enabled:f.get('enabled')==='true'});
  notify('接入配置已保存');await refresh();
 });
 document.querySelector('#scan-now').onclick=async()=>{try{const r=await intake.scan();notify(r.skipped?('本轮跳过：'+r.skipped):('扫描完成，发现 '+r.scanned+' 个交接单'));await refresh();}catch(e){notify(e.message,true);}};
 loadView('waiting').catch(e=>notify(e.message,true));
}
