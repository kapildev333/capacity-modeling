"use strict";
const $ = id => document.getElementById(id);
const controls = {
  http: [
    ["peak_rps", "Peak requests / s", 1200],
    ["tested_rps_per_pod", "Tested requests / s per pod", 100],
    ["usable_fraction", "Usable share (0.01–1)", 0.8],
    ["zones", "Total zones", 3],
    ["zones_lost", "Zones lost", 1],
    ["retry_multiplier", "Retry multiplier", 1],
    ["skew_multiplier", "Routing skew", 1],
    ["db_budget_qps", "Database queries / s limit", 1600],
    ["queries_per_request", "Queries per request", 1],
    ["pod_slots_per_zone", "Slots per zone", 10],
  ],
  worker: [
    ["arrival_jobs_s", "New jobs / s", 60],
    ["backlog_jobs", "Pending jobs", 6000],
    ["drain_seconds", "Deadline (seconds)", 300],
    ["usable_jobs_s_per_worker", "Jobs / s per worker", 10],
    ["worker_slots", "Available workers", 10],
  ],
};
for (const fields of Object.values(controls)) fields.push(["unit_hour_usd","USD per unit-hour",0.04]);
const fmt = n => n.toLocaleString("en-US",{maximumSignificantDigits:17});
let mode, old, current, generation = 0, timer;
function node(tag,content="",style="") {
  const el = document.createElement(tag);
  el.textContent = content;
  el.className = style;
  return el;
}
function select(kind) {
  mode = kind;
  old = null;
  for (const k of Object.keys(controls)) $(k).setAttribute("aria-pressed",String(k===mode));
  $("fields").replaceChildren(...controls[kind].map(([id,name,v])=>{
    const label = node("label", name);
    const input = node("input");
    Object.assign(input,{type:"number",name:id,value:v,required:true,min:0,step:"any"});
    label.append(input);
    return label;
  }));
  schedule();
}
function schedule() {
  clearTimeout(timer);
  const seq=++generation;
  $("export").disabled=true;
  $("compare").disabled=true;
  $("error").hidden=true;
  current=null;
  timer=setTimeout(async()=>{
    try {
      const scenario={schema:"1.0",model:mode+".v1",evidence:"synthetic-dashboard"};
      for (const i of $("fields").elements) {
        if(!i.checkValidity()) throw Error("Enter a non-negative number for "+i.name+".");
        scenario[i.name]=i.valueAsNumber;
      }
      const response=await fetch("/v1/plans",{
        method:"POST",headers:{"Content-Type":"application/json",
        Authorization:"Bearer "+document.querySelector("meta[name=session]").content},
        body:JSON.stringify(scenario)
      });
      const plan=await response.json();
      if(seq!==generation) return;
      if(!response.ok) throw Error(Array.isArray(plan.detail) ?
        plan.detail.map(e=>e.loc.at(-1)+" — "+e.msg).join(" ") : "Reload to start a new session.");
      current={scenario,plan};
      render();
      $("results").hidden=false;
      $("compare").disabled=$("export").disabled=false;
    } catch(e) {
      if(seq!==generation) return;
      $("results").hidden=true;
      $("error").hidden=false;
      $("error").textContent=e.message;
    }
  },125);
}
function bar(label,count,offline,end) {
  const row=node("div","","bar"+(offline?" off":""));
  const track=node("div","","track");
  for(let i=0;i<Math.min(24,count);i++) track.append(node("i"));
  row.append(node("span",label),track,node("b",end));
  $("chart").append(row);
}
function render() {
  const {scenario:s,plan:p}=current,d=p.details,http=mode==="http";
  $("status").textContent=p.status;
  $("status").className=p.status;
  const metrics=[[fmt(p.total_units),http?"Total pods":"Workers"],
    http?[fmt(d.surviving_pods),"After zone loss"]:[fmt(d.drain_seconds)+"s","Drain time"],
    [p.cost_usd.toLocaleString("en-US",{style:"currency",currency:"USD",minimumFractionDigits:2}),"Cost for 730 hours"]];
  document.querySelector(".metrics").replaceChildren(...metrics.map(([n,label])=>{
    const m=node("div","","metric");
    m.append(node("b",n),node("span",label));return m;
  }));
  $("compare").textContent=old?"Clear baseline":"Pin baseline";
  const delta=(a,b)=>(a>b?"+":"")+fmt(Number((a-b).toFixed(2)));
  $("comparison").textContent=old?
    "Baseline "+fmt(old.total_units)+" · Change "+delta(p.total_units,old.total_units)+" "+p.unit+"s · "+delta(p.cost_usd,old.cost_usd)+" USD over 730 hours":"";
  $("chart").replaceChildren();
  if(http) {
    $("visual").textContent="Zone allocation";
    for(let i=0;i<s.zones;i++) {
      const lost=i>=s.zones-s.zones_lost;
      bar("Zone "+(i+1),d.pods_per_zone,lost,lost?"Offline":fmt(d.pods_per_zone)+" pods");
    }
    $("caption").textContent=fmt(d.surviving_capacity_rps)+" requests/s after rerouting for "+
      fmt(d.effective_rps)+" attempts/s. "+fmt(d.reserve_pods)+" additional pods beyond peak-only sizing."+
      (d.pods_per_zone>24?" Each row is grouped into 24 segments.":"");
  } else {
    $("visual").textContent="Worker allocation";
    bar("Pool",p.total_units,false,fmt(p.total_units)+" workers");
    $("caption").textContent=fmt(d.capacity_jobs_s)+" jobs/s available from this pool. "+
      fmt(d.required_jobs_s)+" jobs/s needed for arrivals and backlog."+(p.total_units>24?" Pool grouped into 24 segments.":"");
  }
  $("limits").replaceChildren(...p.constraints.map(c=>{
    const row=node("div","","limit");
    row.append(node("span",c.name.replaceAll("_"," ")),node("span",fmt(c.required)+" needed / "+
      (c.available===null?"unknown":fmt(c.available))),node("span",c.state,"badge "+c.state));return row;
  }));
  $("notes").textContent=p.warnings.join(" ");
  $("trace").replaceChildren(...p.trace.map(t=>node("li",t)));
}
$("fields").oninput=schedule;
$("fields").onsubmit=e=>e.preventDefault();
$("http").onclick=()=>select("http");
$("worker").onclick=()=>select("worker");
$("reset").onclick=()=>select(mode);
$("compare").onclick=()=>{old=old?null:current.plan;render()};
$("export").onclick=()=>{
  const url=URL.createObjectURL(new Blob([JSON.stringify(current,null,2)],{type:"application/json"}));
  const a=node("a");a.href=url;a.download="capacity-"+mode+".json";a.click();
  setTimeout(()=>URL.revokeObjectURL(url),2000);
};
select("http");
