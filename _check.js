
// ===== 通用 =====
function toast(msg){const t=document.createElement('div');t.className='toast';t.textContent=msg;document.getElementById('toast-wrap').appendChild(t);setTimeout(()=>{t.style.opacity='0';t.style.transition='opacity .3s';setTimeout(()=>t.remove(),300)},2000)}
function switchPage(p){document.querySelectorAll('.page,.navbar-vertical .nav-link').forEach(e=>e.classList.remove('active'));document.getElementById('page-'+p).classList.add('active');const links=document.querySelectorAll('.navbar-vertical .nav-link');links.forEach(l=>{if((l.getAttribute('onclick')||'').includes("'"+p+"'"))l.classList.add('active')});if(p==='resume'){loadResume();loadProfile()}else if(p==='dashboard')loadDashboard();else if(p==='jobs')loadJobs();else if(p==='aggregate')loadAggregate()}
function closeAnalyzeModal(){document.getElementById('analyze-modal').style.display='none'}

let _originalSnapshot='';

// ===== 认证 =====
async function checkAuth(){
  try{const r=await fetch('/api/auth/status');const d=await r.json();
    if(d.logged_in){
      document.getElementById('login-wrap').style.display='none';
      document.getElementById('app-wrap').style.display='block';
      document.querySelector('.user-name').textContent=d.username;
      switchPage('dashboard');return true;
    }
  }catch(e){}
  return false;
}
function toggleMode(){
  const mode=document.getElementById('auth-mode').value;
  if(mode==='login'){
    document.getElementById('auth-mode').value='register';
    document.getElementById('auth-btn').textContent='注册';
    document.getElementById('auth-switch').innerHTML='已有账号？<span class=\"text-primary\">去登录</span>';
    document.getElementById('confirm-field').style.display='block';
    document.getElementById('profile-fields').style.display='block';
  }else{
    document.getElementById('auth-mode').value='login';
    document.getElementById('auth-btn').textContent='登录';
    document.getElementById('auth-switch').innerHTML='没有账号？<span class=\"text-primary\">立即注册</span>';
    document.getElementById('confirm-field').style.display='none';
    document.getElementById('profile-fields').style.display='none';
  }
  document.getElementById('auth-err').textContent='';
}
async function doAuth(){
  const mode=document.getElementById('auth-mode').value;
  const u=document.getElementById('auth-user').value.trim();
  const p=document.getElementById('auth-pass').value;
  const errEl=document.getElementById('auth-err');
  errEl.textContent='';
  if(!u||u.length<2){errEl.textContent='用户名至少2位';return;}
  if(!p||p.length<3){errEl.textContent='密码至少3位';return;}
  if(mode==='register'){
    const c=document.getElementById('auth-confirm').value;
    if(p!==c){errEl.textContent='两次密码不一致';return;}
    const r=await fetch('/api/auth/register',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({
      username:u,password:p,
      grade:document.getElementById('auth-grade').value,
      job_type:document.getElementById('auth-jobtype').value,
      target_role:document.getElementById('auth-role').value,
      major:document.getElementById('auth-major').value.trim()
    })});
    const d=await r.json();
    if(!r.ok){errEl.textContent=d.error;return;}
    document.getElementById('auth-pass').value='';
    toggleMode();
    errEl.textContent=d.info;
    return;
  }
  const r=await fetch('/api/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username:u,password:p})});
  const d=await r.json();
  if(!r.ok){errEl.textContent=d.error;return;}
  document.getElementById('login-wrap').style.display='none';
  document.getElementById('app-wrap').style.display='block';
  document.querySelector('.user-name').textContent=d.username;
  switchPage('dashboard');
}
function doLogout(){fetch('/api/auth/logout',{method:'POST'}).then(()=>location.reload())}

// ===== 用户画像 =====
let _profile={};
async function loadProfile(){
  const r=await fetch('/api/auth/status');const d=await r.json();
  _profile=d;
  const bar=document.getElementById('resume-profile-bar');
  if(!bar)return;
  if(d.target_role||d.grade||d.job_type||d.major){
    bar.style.display='flex';
    document.getElementById('rpb-role').textContent=d.target_role||'未设置';
    const parts=[];
    if(d.grade)parts.push(d.grade);
    if(d.job_type)parts.push('找'+d.job_type);
    if(d.major)parts.push(d.major+'专业');
    document.getElementById('rpb-extra').textContent='· '+parts.join(' · ');
  }else{bar.style.display='none'}
}
function editProfile(){
  document.getElementById('pm-grade').value=_profile.grade||'';
  document.getElementById('pm-jobtype').value=_profile.job_type||'';
  document.getElementById('pm-role').value=_profile.target_role||'';
  document.getElementById('pm-major').value=_profile.major||'';
  new bootstrap.Modal(document.getElementById('profile-modal')).show();
}
async function saveProfile(){
  const body=JSON.stringify({
    grade:document.getElementById('pm-grade').value,
    job_type:document.getElementById('pm-jobtype').value,
    target_role:document.getElementById('pm-role').value,
    major:document.getElementById('pm-major').value.trim()
  });
  const r=await fetch('/api/auth/profile',{method:'PUT',headers:{'Content-Type':'application/json'},body});
  if(r.ok){bootstrap.Modal.getInstance(document.getElementById('profile-modal')).hide();loadProfile();toast('画像已更新')}
}

// ===== 仪表盘 =====
async function loadDashboard(){
  const r=await fetch('/api/dashboard');const d=await r.json();
  document.getElementById('stat-total').textContent=d.total||0;
  document.getElementById('stat-interview').textContent=d.interview||0;
  document.getElementById('stat-upcoming').textContent=d.upcoming||0;
  document.getElementById('stat-offer').textContent=d.offer||0;
  // 日历
  const cal=document.getElementById('calendar');
  const events=(d.events||[]).reduce((a,e)=>{a[e.date]=e.title;return a;},{});
  const now=new Date();const y=now.getFullYear(),m=now.getMonth();
  const first=new Date(y,m,1);const last=new Date(y,m+1,0);
  const days=['日','一','二','三','四','五','六'];
  cal.innerHTML='<div style="grid-column:1/-1;font-weight:600;margin-bottom:4px">'+y+'年'+(m+1)+'月</div>'+days.map(d=>'<div style="color:var(--tblr-muted);font-weight:600">'+d+'</div>').join('');
  for(let i=0;i<first.getDay();i++)cal.innerHTML+='<div></div>';
  for(let d=1;d<=last.getDate();d++){
    const dateStr=y+'-'+String(m+1).padStart(2,'0')+'-'+String(d).padStart(2,'0');
    const e=events[dateStr];
    const isToday=d===now.getDate();
    cal.innerHTML+=`<div style="padding:4px;border-radius:4px;${isToday?'background:var(--tblr-primary-lt)':''}${e?';font-weight:700;color:var(--tblr-primary)':''}">${d}${e?`<br><span style="font-size:10px">${e}</span>`:''}</div>`;
  }
}

// ===== 职位追踪 =====
function showAddForm(id){
  document.getElementById('edit-id').value='';
  document.getElementById('job-company').value='';
  document.getElementById('job-position').value='';
  document.getElementById('job-city').value='';
  document.getElementById('job-url').value='';
  document.getElementById('job-note').value='';
  document.getElementById('job-batch').value='校招';
  document.getElementById('job-status').value='待投递';
  document.getElementById('btn-analyze').classList.add('d-none');
  document.getElementById('add-form-card').style.display='block';
  if(id){
    // 编辑已有
    fetch('/api/jobs/'+id).then(r=>r.json()).then(j=>{
      document.getElementById('edit-id').value=j.id;
      document.getElementById('job-company').value=j.company||'';
      document.getElementById('job-position').value=j.position||'';
      document.getElementById('job-city').value=j.city||'';
      document.getElementById('job-url').value=j.url||'';
      document.getElementById('job-note').value=j.note||'';
      document.getElementById('job-batch').value=j.batch||'校招';
      document.getElementById('job-status').value=j.status||'待投递';
      if(j.url)document.getElementById('btn-analyze').classList.remove('d-none');
    });
  }
}
async function saveJob(){
  const id=document.getElementById('edit-id').value;
  const body={
    company:document.getElementById('job-company').value,
    position:document.getElementById('job-position').value,
    city:document.getElementById('job-city').value,
    url:document.getElementById('job-url').value,
    note:document.getElementById('job-note').value,
    batch:document.getElementById('job-batch').value,
    status:document.getElementById('job-status').value
  };
  const method=id?'PUT':'POST';
  const url=id?`/api/jobs/${id}`:'/api/jobs';
  const r=await fetch(url,{method,headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  if(r.ok){document.getElementById('add-form-card').style.display='none';loadJobs();toast(id?'已更新':'已添加')}
  else toast('保存失败');
}
async function loadJobs(){
  const r=await fetch('/api/jobs');const jobs=await r.json();
  const tbody=document.getElementById('jobs-tbody');
  const empty=document.getElementById('jobs-empty');
  if(!jobs.length){tbody.innerHTML='';empty.style.display='block';return}
  empty.style.display='none';
  const colors={'待投递':'secondary','已投递':'primary','已测评':'warning','待笔试':'info','待面试':'purple','面试中':'success','已结束':'danger'};
  tbody.innerHTML=jobs.map(j=>`<tr>
    <td><a href="${j.url||'#'}" target="_blank" class="text-reset">${j.company||''}</a></td>
    <td>${j.position||''}</td><td>${j.city||''}</td><td>${j.batch||''}</td>
    <td><span class="status-badge bg-${colors[j.status]||'secondary'}-lt text-${colors[j.status]||'secondary'}">${j.status||''}</span></td>
    <td class="text-muted small">${(j.updated_at||'').slice(0,10)}</td>
    <td>
      <button class="btn btn-xs btn-ghost-primary" onclick="showAddForm(${j.id})" title="编辑"><i class="ti ti-edit"></i></button>
      <button class="btn btn-xs btn-ghost-danger" onclick="deleteJob(${j.id})" title="删除"><i class="ti ti-trash"></i></button>
    </td></tr>`).join('');
  loadDashboard();
}
async function deleteJob(id){if(!confirm('确认删除？'))return;await fetch('/api/jobs/'+id,{method:'DELETE'});toast('已删除');loadJobs()}
async function saveSelect(el){const id=el.dataset.id;const field=el.dataset.field;const val=el.value;await fetch('/api/jobs/'+id,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({[field]:val})});loadJobs()}

function analyzeJob(){
  const url=document.getElementById('job-url').value;
  const company=document.getElementById('job-company').value;
  const position=document.getElementById('job-position').value;
  document.getElementById('analyze-url').value=url;
  document.getElementById('analyze-jd').value='';
  document.getElementById('analyze-result').style.display='none';
  document.getElementById('analyze-btn').disabled=false;
  new bootstrap.Modal(document.getElementById('analyze-modal')).show();
}
async function runModalAnalysis(){await doAnalysis(document.getElementById('analyze-url').value,document.getElementById('analyze-jd').value,'analyze-result','analyze-btn',true)}
async function runAnalysis(){const url=document.getElementById('job-url').value;const jd='';await doAnalysis(url,jd,'analyze-result','analyze-btn',false)}
async function doAnalysis(url,text,cardId,btnId,isModal){
  const btn=document.getElementById(btnId);btn.disabled=true;btn.innerHTML='<span class="spinner-border spinner-border-sm me-1"></span>分析中...';
  try{
    const r=await fetch('/api/analyze',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url,text})});
    const d=await r.json();
    if(d.error){toast(d.error);btn.disabled=false;btn.innerHTML='<i class="ti ti-robot me-1"></i>开始分析';return}
    document.getElementById('analyze-result').style.display='block';
    document.getElementById('analyze-match').textContent=(d.match||'N/A')+'%';
    document.getElementById('analyze-company').textContent=d.company||'';
    document.getElementById('analyze-position').textContent=d.position||'';
    document.getElementById('analyze-city').textContent=d.city||'';
  }catch(e){toast('分析失败')}
  btn.disabled=false;btn.innerHTML='<i class="ti ti-robot me-1"></i>开始分析';
}
async function saveAnalysis(company,position,match,city,url,closeModal){
  const r=await fetch('/api/jobs',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({company,position,match,city,url,status:'待投递',batch:'校招'})});
  if((await r.json()).ok){toast('已录入追踪表');loadJobs();if(closeModal){bootstrap.Modal.getInstance(document.getElementById('analyze-modal')).hide()}else switchPage('jobs')}
}

// ===== 职位信息 =====
async function loadAggregate(){
  const filter=document.getElementById('agg-filter').value;
  const search=document.getElementById('agg-search').value;
  const params=new URLSearchParams();if(filter)params.set('role',filter);if(search)params.set('search',search);
  const r=await fetch('/api/aggregate/jobs?'+params);const d=await r.json();
  const tbody=document.getElementById('aggregate-tbody');
  tbody.innerHTML=(d.items||[]).map(j=>`<tr>
    <td><b>${j.company||''}</b></td><td>${j.category||''}</td><td>${j.batch||''}</td>
    <td><span class="status-badge bg-${j.status_text==='进行中'?'success':'secondary'}-lt text-${j.status_text==='进行中'?'success':'secondary'}">${j.status_text||''}</span></td>
    <td class="text-muted small">${(j.update_date||'')}</td>
    <td>
      <button class="btn btn-xs fav-btn ${j.favorite?'':'inactive'}" onclick="toggleFavorite(${j.id},this)"><i class="ti ti-star${j.favorite?'-filled':''}"></i></button>
      <button class="btn btn-xs btn-ghost-success" onclick="importAgg(${j.id},this)"><i class="ti ti-plus"></i></button>
    </td></tr>`).join('');
}
async function toggleFavorite(aggId,btn){
  const r=await fetch('/api/aggregate/jobs/'+aggId+'/favorite',{method:'POST'});const d=await r.json();
  if(d.ok){loadAggregate();toast(d.info)}
}
async function refreshAggregate(){toast('刷新中...');const r=await fetch('/api/aggregate/refresh',{method:'POST'});const d=await r.json();if(d.error)toast(d.error);else{loadAggregate();toast(d.info||'已刷新')}}
async function importAgg(aggId,btn){
  const r=await fetch('/api/aggregate/jobs/'+aggId+'/import',{method:'POST'});const d=await r.json();
  if(d.ok){toast('已导入追踪表');loadJobs()}else toast(d.error||'导入失败')
}

// ===== 简历优化 =====
async function loadResume(){
  const r=await fetch('/api/resume');const d=await r.json();
  document.getElementById('resume-editor').value=d.text||'';
  _originalSnapshot=d.text||'';
}
async function saveResume(){
  const text=document.getElementById('resume-editor').value;
  await fetch('/api/resume',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text})});
  _originalSnapshot=text;toast('已保存');
}
async function optimizeResume(){
  const text=document.getElementById('resume-editor').value.trim();
  if(!text){toast('请先填写简历内容');return}
  const btn=event.target;btn.disabled=true;btn.innerHTML='<span class="spinner-border spinner-border-sm me-1"></span>AI优化中...';
  try{
    const r=await fetch('/api/resume/optimize',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text})});
    const d=await r.json();
    if(d.error){toast(d.error);return}
    const editor=document.getElementById('resume-editor');
    _originalSnapshot=editor.value;editor.value=d.revised||'';
    if(d.summary)toast(d.summary.slice(0,100));
  }catch(e){toast('优化失败')}
  btn.disabled=false;btn.innerHTML='<i class="ti ti-robot me-1"></i>优化简历';
}
async function uploadResume(input){
  const file=input.files[0];if(!file)return;toast('解析中...');
  const fd=new FormData();fd.append('file',file);
  const r=await fetch('/api/resume/upload',{method:'POST',body:fd});const d=await r.json();
  if(d.error){toast(d.error);return}
  document.getElementById('resume-editor').value=d.text||'';
  _originalSnapshot=d.text||'';toast('已解析');
}
async function refineResume(){
  const text=document.getElementById('resume-editor').value.trim();
  if(!text)return;
  const r=await fetch('/api/resume/optimize',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text,mode:'refine'})});
  const d=await r.json();
  if(d.error){toast(d.error);return}
  document.getElementById('resume-editor').value=d.revised||text;
  toast('已精炼');
}
async function optimizeJd(){
  const text=document.getElementById('resume-editor').value.trim();
  const jd=document.getElementById('jd-input').value.trim();
  if(!text||!jd){toast('请填写简历和JD');return}
  const btn=event.target;btn.disabled=true;btn.innerHTML='<span class="spinner-border spinner-border-sm me-1"></span>AI优化中...';
  try{
    const r=await fetch('/api/resume/optimize-jd',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text,jd})});
    const d=await r.json();
    if(d.error){toast(d.error);return}
    _originalSnapshot=document.getElementById('resume-editor').value;
    document.getElementById('resume-editor').value=d.revised||'';
    if(d.summary)toast(d.summary.slice(0,100));
  }catch(e){toast('优化失败')}
  btn.disabled=false;btn.innerHTML='<i class="ti ti-robot me-1"></i>按JD定向优化';
}

// ===== 启动 =====
checkAuth();
