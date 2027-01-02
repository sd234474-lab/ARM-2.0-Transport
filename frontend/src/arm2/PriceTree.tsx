import {useEffect, useRef, useState} from 'react';
import {api} from '../api';
import {detail} from './api';
import {ErrorMessage,useLoad} from './shared';
import QuantityMatrix from './QuantityMatrix';
import './price.css';

type N = string|null;
type Comparison={calc:N;signed:N;delta:N;before:N;change:N};
type Sub={contract:string;revision:string;term:number;name:string;origin:string;tariff:string;coefficient:string;proposed:string;difference:string;assigned:string;
  assignments:{area:string;source:string;share:N;amount:N;limit:N;role:string}[]};
type Correction={token:string;target:string;name:string;possible:boolean;confirmed:boolean;rounded:string;total:string;control:string;
  residual:string;delta:string;final?:string;last?:string;history:{confirm:boolean;delta:string;author:string;time:string;reason:string}[]};
type Line={work_id:string;area:N;id:number;rc:string;position:string;name:string;work:string;method:string;unit:string;source:string;error:N;
  raw_base:N;raw_cost:N;basis:Comparison;amount:Comparison;volume:Comparison;tariff:string;multiple:N;proportion:N;scales:(number|null)[];
  formula:{name:string;unit:string;value:N;factor:string;contribution:N;subtract:boolean;rc:N}[];
  match:boolean;editable:boolean;balance?:Correction;sub?:Sub;periods:{start:string;end:string;id:number;sub?:Sub}[]};
type Stage={document?:string;effective:string;document_date:N;number:string;name:string;start:string;end:string;amount:Comparison;match:boolean;lines:Line[]};
type Report={amount:Comparison;stages:Stage[];match:boolean};
type Parts={areas:{id:string;name:string;base:N;amount:N;parts:{id:string;op:string;name:string;unit:string;source:N;value:N;factor:string;
  contribution:N;version?:{from:string;to:N;certainty:string;method:string};origin:N;remaining?:string}[]}[];
  complete:boolean;cells:{name:string;id:string;cost:string;once:string;stage_volume:string;base:string;percent:N;items:{name:string;physical:string;factor:string;share:N;value:string}[]}[];
  estimate?:{base:string;volume:string;percent:N;cost:string}};
export type View={day:string;stage:string;revision:string};
type Props={view?:View;update?:(patch:Partial<View>)=>void;territories?:boolean;path:string;focus?:number;stage?:string;day?:string;area?:string;edit?:{version:number;contract:number;approve:boolean;changed:()=>void}};

const date=(v:N)=>v?v.split('-').reverse().join('.'):'—';
const unique=(v:string[])=>Array.from(new Set(v));
const toggle=(v:string[],key:string)=>v.includes(key)?v.filter(x=>x!==key):[...v,key];
function n(v?:N,places=2){
  if(v==null)return '—';
  const [a,b]=v.replace(/^-/,'').split('/');
  const [i,f='']=a.split('.');
  const d=BigInt(b??1)*10n**BigInt(f.length);
  const x=(BigInt(i+f)*10n**BigInt(places)*2n+d)/(2n*d);
  const digits=String(x).padStart(places+1,'0');
  return (v.startsWith('-')&&x?'−':'')+BigInt(digits.slice(0,-places)).toLocaleString('ru-RU')+','+digits.slice(-places);
}
const exact=(v?:N)=>v==null?'—':v.includes('/')?v:v.split('.').map((x,i)=>i?x:x.replace(/\B(?=(\d{3})+(?!\d))/g,' ')).join(',');
function Num({v,u=''}:{v?:N;u?:string}){
  return <span className="rc-num" title={exact(v)}>{n(v)} {u}</span>;
}
function Summary({amount,match}:{amount:Comparison;match:boolean}){
  return <div className="rc-summary">{(['calc','signed','delta'] as const).map((key,i)=>
    <div key={key}>{['По расчёту','По договору','Отклонение'][i]}<strong><Num v={amount[key]} u="₽"/></strong></div>)}
    <b data-bad={!match}>{match?'Сверено':'Требуется сверка'}</b></div>;
}
export default function PriceTree(props:Props){
  const {path,focus,stage,day,edit}=props;
  const data=useLoad(signal=>detail<Report>(path+'?history=false',signal),[path,edit?.version]);
  const [search,find]=useState('');
  const [local,setFilter]=useState(stage??'');
  const filter=props.view?.stage??local;
  const [work,setWork]=useState('');
  const [d,setDay]=useState(day??'');
  const when=props.view?.day??d;
  const all=data.data?.stages.flatMap(s=>s.lines)??[];
  const hit=(r:Line)=>!focus||r.periods.some(p=>p.id===focus);
  const visible=(r:Line)=>hit(r)&&(!work||work===r.work_id)&&(!when||r.periods.some(p=>p.start<=when&&when<p.end))&&
        [r.name,r.position,r.work].join(' ').toLowerCase().includes(search.trim().toLowerCase());
  return <div className="rc-tree">
    <ErrorMessage error={data.error} retry={data.reload}/>
    {data.loading?<p role="status">Рассчитываем стоимость…</p>:data.data&&<>
    <Summary {...data.data}/>
    {!focus&&<div className="arm2-actions">
      <input type="search" aria-label="Поиск позиции" placeholder="Номер, вид работы, позиция" value={search} onChange={e=>find(e.target.value)}/>
      <select aria-label="Этап расчёта" value={filter} onChange={e=>props.update?props.update({stage:e.target.value}):setFilter(e.target.value)}><option value="">Все этапы</option>
      {data.data.stages.map(s=><option key={s.number} value={s.number}>{s.name}</option>)}</select>
      <select aria-label="Вид работы" value={work} onChange={e=>setWork(e.target.value)}><option value="">Все работы</option>
      {unique(all.map(r=>r.work_id)).map(w=><option value={w} key={w}>{all.find(x=>x.work_id===w)?.work}</option>)}</select>
      <label>На дату <input type="date" value={when} onChange={e=>props.update?props.update({day:e.target.value}):setDay(e.target.value)}/></label>
    </div>}
    {props.territories?<TerritoryTree path={path} lines={data.data.stages.filter(s=>!filter||filter===s.number).flatMap(s=>s.lines.filter(visible))} when={when}/>:data.data.stages.map(s=>{
      if(filter&&filter!==s.number)return null;
      const lines=s.lines.filter(visible);
      if(!lines.length)return null;
      return <details key={s.number} open={!!(focus||filter||work||search)}>
        <summary>{s.name} · {date(s.start)} — до {date(s.end)} (искл.) · Позиций {lines.length} из {s.lines.length}
          <b><Num v={s.amount.calc} u="₽"/> · Δ {n(s.amount.delta)} ₽ · {s.match?'Сверено':'Проверить'}</b></summary>
        <Summary {...s}/><small>Действует с {date(s.effective)} · Документ {date(s.document_date)} {s.document&&<a target="_blank" rel="noreferrer" href={path.split("/revisions/")[0]+"/documents/"+s.document}>Основание</a>} {s.amount.before!=null&&<> · Прежняя редакция {n(s.amount.before)} ₽</>}</small>
        {unique(lines.map(l=>l.work_id)).map(w=><details key={w} open={!!(focus||work||search)}>
          <summary>{lines.find(l=>l.work_id===w)?.work} · {lines.filter(l=>l.work_id===w).length}</summary>
          {lines.filter(l=>l.work_id===w).map(r=><details key={r.id} open={!!focus}>
            <summary>№ {r.position} · {r.name}<b data-bad={!r.match}><Num v={r.amount.calc} u="₽"/> · {r.match?'Сверено':'Проверить'}</b></summary>
            <Position key={when} {...props} line={r} day={when} all={all}/>
          </details>)}
        </details>)}
      </details>;
    })}
    {!!all.length&&!all.some(visible)&&<p>Нет позиций по выбранным условиям.</p>}
    {!all.length&&<p>Расчётных позиций пока нет.</p>}
    </>}
  </div>;
}

function Position({line:r,all,...props}:Props&{line:Line;all:Line[]}){
  const {path,edit,day,focus}=props;
  const [period,select]=useState('');
  const p=r.periods.find(x=>period?x.start===period:day?x.start<=day&&day<x.end:x.id===(focus||r.id))??r.periods[0];
  const sub=p.sub??r.sub;
  const formula=(numbers:boolean)=>r.formula.map((t,i)=>(i?t.subtract?' − ':' + ':'')+
    (numbers?exact(t.value):t.name)+' × '+exact(t.factor)).join('');
  return <div className="rc-body">
    <label>Период <select value={p.start} onChange={e=>props.update?props.update({day:e.target.value}):select(e.target.value)}>{r.periods.map(x=>
      <option key={x.start} value={x.start}>{date(x.start)} — до {date(x.end)} (искл.)</option>)}</select></label>
    <details><summary>Источник позиции</summary>{r.source} · {r.area}</details>
    {!r.error&&<Lazy><RateMatrix {...props} key={p.start+(day||'')} line={r} term={p.id} when={day&&p.start<=day&&day<p.end?day:p.start}/></Lazy>}
    {r.error&&<p role="alert">{r.error}</p>}
    {sub?<section><h4>{sub.name} · муниципальный контракт</h4>
      <p>Тариф МК {exact(sub.tariff)} × коэффициент субподряда {exact(sub.coefficient)} → {n(sub.proposed)} ₽ после округления до копеек.
        Тариф договора {exact(r.tariff)} ₽ · разница {n(sub.difference)} ₽</p>
    </section>:r.formula.length?<><p>{formula(false)}{r.proportion&&' · доля этапа '+r.proportion}</p>
      <strong>({formula(true)}){r.proportion&&' × '+r.proportion} = {exact(r.raw_base)} {r.unit}</strong>
      {r.formula.map(t=>t.rc&&all.find(x=>x.rc===t.rc)&&<details key={t.rc}><summary>{t.name} · исходный объём</summary>
        <Lazy><PriceTree path={path} focus={all.find(x=>x.rc===t.rc)?.id}/></Lazy></details>)}</>:<p>Прямой объём по документу · {exact(r.raw_base)} {r.unit}</p>}
    <p>{r.multiple?'База за одно выполнение':'База'} {exact(r.basis.calc)} {r.unit}{r.multiple&&' × кратность '+exact(r.multiple)}
      {' → '}{exact(r.volume.calc)} {r.unit} × тариф {exact(r.tariff)} ₽ = {exact(r.raw_cost)} ₽</p>
    <small>Округление до ближайшего, половины вверх · {r.scales.map((s,i)=>['база','объём','стоимость'][i]+' — '+(s==null?'без округления':s+' зн.')).join(' · ')}</small>
    <table><thead><tr><th>Показатель</th><th>Расчёт АРМ</th><th>По документу</th><th>Расчёт − документ</th></tr></thead>
    <tbody>{[r.basis,r.volume,r.amount].map((v,i)=><tr key={i}><th>{['База','Объём этапа','Стоимость'][i]}, {i===2?'₽':r.unit}</th>
      <td>{exact(v.calc)}</td><td>{v.signed===null?'Не указано':exact(v.signed)}</td><td>{exact(v.delta)}</td></tr>)}</tbody></table>
    {!sub&&r.balance&&<Balance b={r.balance} line={r} path={path} edit={edit}/>}
    {edit&&r.editable&&<Edit line={r} path={path} edit={edit}/>}
  </div>;
}

function Lazy({children}:{children:React.ReactNode}){
  const ref=useRef<HTMLDivElement>(null);
  const [visible,show]=useState(false);
  useEffect(()=>{
    const parent=ref.current?.closest('details');
    const onOpen=()=>{if(parent?.open)show(true)};
    onOpen(); parent?.addEventListener('toggle',onOpen);
    return ()=>parent?.removeEventListener('toggle',onOpen);
  },[]);
  return <div ref={ref}>{visible&&children}</div>;
}

function Territories({path,area,line,term,when,edit}:Props&{term:number;line:Line;when:string}){
  const id=area;
  const [chosen,set]=useState<string[]>([]);
  const [ops,choose]=useState<string[]>([]);
  const [stage,mode]=useState(false);
  const query=new URLSearchParams({day:when,stage:String(stage)});
  if(id)query.set('area',id);
  chosen.forEach(c=>query.append('chosen',c));
  ops.forEach(o=>query.append('components',o));
  const url=path+'/'+term+'?'+query;
  const {loading,error,reload,data}=useLoad(signal=>detail<Parts>(url,signal),[url]);
  const previous=useRef<Parts|null>(null);
  useEffect(()=>{if(data)previous.current=data},[data]);
  const shown=error?undefined:data??previous.current;
  const a=shown?.areas.find(x=>x.id===id);
  const e=data?.estimate;
  const [focus,open]=useState('');
  const back=useRef<HTMLButtonElement|null>(null);
  return <>
    <ErrorMessage error={error} retry={reload}/>
    {loading&&<p role="status">Расчёт по территории…</p>}

    {a&&shown&&<>
      <h4>МК · {a.name} · база <Num v={a.base} u={line.unit}/> · до округления {exact(a.amount)} ₽</h4>
      <table><thead><tr><th>Состав ОП</th><th>Физический объём</th><th>Коэффициент</th><th>Вклад</th><th>Источник</th></tr></thead>
      <tbody>{a.parts.map(t=><tr key={t.op}><td>
        <input aria-label={'Учесть '+t.name} type="checkbox" disabled={t.value==null} checked={ops.includes(t.op)}
          onChange={()=>{choose(toggle(ops,t.op));set([])}}/>
        <button type="button" disabled={!t.id} onClick={e=>{back.current=e.currentTarget;open(t.id)}}>{t.name}</button></td>
        <td>{t.value==null?'В источнике нет значения':exact(t.value)+' '+t.unit}</td><td>{exact(t.factor)}</td>
        <td>{exact(t.contribution)}</td><td><details><summary>Источник</summary>{t.source}</details>
          {t.version&&<small>{t.version.certainty==='CONDITIONAL'?'Условное':'Уточнённое'} · {t.version.method==='EVEN'?'поровну':t.version.method==='SHARES'?'по долям':'по объёмам'} · с {date(t.version.from)} · {t.origin}</small>}
          {t.remaining&&<small>Остаток {exact(t.remaining)}</small>}</td></tr>)}</tbody></table>
      {focus&&<div><button type="button" onClick={()=>{open('');back.current?.focus()}}>Вернуться к расчёту</button>
        <QuantityMatrix key={focus} focus={focus} initial={when} label={a.name} path={path.replace(/price$/,'matrix')}/>
        {edit&&<Edit line={line} op={focus} path={path} edit={edit}/>}</div>}
      <div className="arm2-actions"><strong>Предварительная оценка</strong>
        <select aria-label="Режим оценки" value={stage?'stage':'once'} onChange={ev=>mode(ev.target.value==='stage')}>
          <option value="once">За один раз</option><option value="stage">За этап</option></select>
        {!loading&&e&&<><Num v={e.volume} u={line.unit}/><Num v={e.percent} u="%"/><Num v={e.cost} u="₽"/>
          <details><summary>Точно</summary>{exact(e.volume)} {line.unit} · {exact(e.percent)} % · {exact(e.cost)} ₽</details></>}
      </div>
      {!shown.complete&&<p>Нет полного распределения по клеткам. Итог по клеткам недоступен.</p>}
      {shown.cells.map(c=><div key={c.id} className="rc-cell"><input type="checkbox" aria-label={c.name} disabled={!shown.complete}
        checked={chosen.includes(c.id)} onChange={()=>{set(toggle(chosen,c.id));choose([])}}/>
        <details><summary>{c.name} · <Num v={c.base} u={line.unit}/> · <Num v={c.percent} u="%"/></summary>
          {c.items.map((x,i)=><div key={i}>{x.name} · доля {exact(x.share)} · {exact(x.physical)} × {exact(x.factor)} = {exact(x.value)}</div>)}
          База {exact(c.base)} {line.unit} · за раз {exact(c.once)} ₽ · за этап {exact(c.stage_volume)} {line.unit} · {exact(c.cost)} ₽</details></div>)}
    </>}
  </>;
}

type Editing={path:string;line:Line;edit:NonNullable<Props['edit']>;op?:string;correction?:Correction};
function Balance({b,line,path,edit}:{b:Correction;line:Line;path:string;edit:Props['edit']}){
  return <details><summary>Балансировка · поправка {n(b.delta)} ₽</summary>
    <p>Точно {exact(b.total)} ₽ · итого до копеек {n(b.control)} ₽ − сумма округлённых частей {n(b.rounded)} ₽ = {n(b.delta)} ₽.
      Отклонение выше сравнивает расчёт с документом.</p>
    {b.possible?<p>{b.name} · Сейчас {n(b.confirmed?b.final:b.last)} ₽ · После подтверждения {n(b.final)} ₽ · остаток {n(b.residual)} ₽ {b.confirmed?'· Подтверждено':''}</p>:
      <p>Сначала устраните расхождение с документом.</p>}
    <details><summary>История решений</summary><Lazy><History url={path.replace(/price$/,'balance-history/')+line.id}/></Lazy></details>
    {edit?.approve&&line.editable&&b.possible&&b.delta!=='0'&&<Edit path={path} line={line} edit={edit} correction={b}/>}
  </details>;
}
function History({url}:{url:string}){
  const {data,error,reload}=useLoad(signal=>detail<Correction['history']>(url,signal),[url]);
  return <><ErrorMessage error={error} retry={reload}/>
    {data?.length===0&&<p>Решений пока нет</p>}
    {data?.map(x=><p key={x.time}>{new Date(x.time).toLocaleString('ru-RU')} · Автор {x.author} · {x.confirm?'Принято':'Отменено'} {n(x.delta)} ₽ · {x.reason}</p>)}</>;
}
function Edit({path,line,edit,op,correction:b}:Editing){
  const [reason,write]=useState('');
  const [error,fail]=useState<unknown>();
  const [busy,wait]=useState(false);
  const [diff,preview]=useState<{before:Report;after:Report}>();
  const [fields,update]=useState<Record<string,N>>({});
  const options:[string,string,N][] = op?[['value','Объём ОП',null]]:[
    ['basis','База по документу',line.basis.signed],['volume','Объём по документу',line.volume.signed],
    ['amount','Стоимость по документу',line.amount.signed],['multiple','Кратность',line.multiple],['tariff','Тариф',line.tariff]];
  if(line.sub&&!op)options.push(['coefficient','Коэффициент субподряда',line.sub.coefficient]);
  async function send(save:boolean,signal?:AbortSignal){
    if(save)wait(true);
    fail(undefined);
    try{
      const data=await api<{before:Report;after:Report}>(path,'POST',{expected_version:edit.version,contract_version:edit.contract,
        op,term:op?undefined:line.id,save,fields,reason,confirm:b?!b.confirmed:undefined,token:b?.token,target:b?.target},signal);
      if(!signal?.aborted){if(save)edit.changed();else preview(data)}
    }catch(err){if(!signal?.aborted)fail(err)}finally{if(save)wait(false)}
  }
  useEffect(()=>{
    preview(undefined);
    if(!Object.keys(fields).length)return;
    const controller=new AbortController();
    const timer=setTimeout(()=>void send(false,controller.signal),400);
    return ()=>{clearTimeout(timer);controller.abort()};
  },[fields]);
  return <details><summary>{b?'Решение по поправке':op?'Изменить ОП черновика':'Изменить условия черновика'}</summary>
    <fieldset disabled={busy} className="arm2-actions">
      {!b&&options.map(([field,label,old])=>{
        const k=field==='multiple'?'multiplicity':field;
        return <label key={k}>{label}<input value={(k in fields?fields[k]:old)??''} onChange={e=>{
          preview(undefined);update({...fields,[k]:e.target.value.replace(',','.')||null})}}/></label>;
      })}
      <label>Основание<input value={reason} onChange={e=>write(e.target.value)}/></label>
      <button type="button" disabled={!reason.trim()||(!b&&!diff)} onClick={()=>void send(true)}>
        {b?b.confirmed?'Отменить поправку':'Подтвердить поправку':'Сохранить изменения'}</button>
      <button type="button" onClick={()=>{update({});write('');fail(undefined)}}>Отмена</button>
    </fieldset>
    <ErrorMessage error={error}/>
    {diff&&<table><thead><tr><th>Изменения</th><th>Было</th><th>Стало</th><th>Изменение</th></tr></thead>
      <tbody>{changes(diff.before,diff.after).map(([name,v],i)=><tr key={i}><th>{name}</th>
      <td>{exact(v.before)}</td><td>{exact(v.calc)}</td><td>{exact(v.change)}</td></tr>)}</tbody></table>}
  </details>;
}
function changes(_before:Report,after:Report):[string,Comparison][]{
  const rows:[string,Comparison][]=[['Договор',after.amount]];
  after.stages.forEach(s=>{rows.push([s.name,s.amount]);s.lines.forEach(r=>{if(r.basis.change!=='0'||r.volume.change!=='0'||r.amount.change!=='0')rows.push([r.name+' · база, '+r.unit,r.basis],[r.name+' · объём, '+r.unit,r.volume],[r.name+' · ₽',r.amount])})});
  return rows;
}
type LinkTarget={contract:string;revision:string;term:number;number:N;name:N;volume?:N;cost?:N};
type Op=Parts['areas'][number]['parts'][number];
type Values=Record<string,N|undefined>;
type Column={name:string;id:string;territory:string;region:string;parts:Op[];methods:string[];links:LinkTarget[];
  base:N;available:N;volume:N;cost:N;original:N;rounded:N;proposal:N;forecast:N;applied:N;final:N;own:N;own_cost:N};
type Sum={physical:Record<string,{value:N;contribution:N}>}&Partial<Record<Metric,N>>;
type Metric='base'|'available'|'volume'|'original'|'cost'|'rounded'|'proposal'|'forecast'|'applied'|'final'|'own';
type Ledger={id:number;work:string;position:string;stage:string;stage_name:string;day:string;unit:string;method:string;
  current:LinkTarget;source:LinkTarget;source_position:string;document:N;columns:Column[];total:Sum;subset:Sum;accessible:N;
  outgoing:LinkTarget[];coefficient:N;source_tariff:string;multiple:string;tariff:string;raw_tariff:N;proposed:N;
  balance?:Values;application?:Values;assignments:(Sub['assignments'][number]&{method:string})[]};
const methodName:Record<string,string>={FULL:'Полностью',SHARE:'Доля',FIXED:'Фиксированный объём',ACCESS:'Только доступ'};
const sourcePath=(s:LinkTarget)=>'/arm2/contract/'+s.contract+'/revisions/'+s.revision+'/price';
function Jump({target,area,day,label}:{target:LinkTarget;area?:string;day:string;label:string}){
  const [active,go]=useState(false);
  const button=useRef<HTMLButtonElement>(null);
  const panel=useRef<HTMLDialogElement>(null);
  useEffect(()=>{if(active)panel.current?.showModal?.()},[active]);
  return <><button type="button" ref={button} onClick={()=>go(true)}>{label} · {target.number||target.name}</button>
    {active&&<dialog className="rc-dialog" ref={panel} onClose={()=>{go(false);button.current?.focus({preventScroll:true})}}>
      <button type="button" onClick={()=>panel.current?.close()}>← Вернуться к выбору</button> {target.number} · {date(day)}
      <PriceTree path={sourcePath(target)} focus={target.term} area={area} day={day}/>
    </dialog>}</>;
}
function Links({m,c}:{m:Ledger;c:Column}){
  return <div>{m.application?<Jump target={m.source} area={c.id} day={m.day} label={'РЦ МК № '+m.source_position}/>:
    c.own!=null&&<>Своими силами <Num v={c.own} u={m.unit}/> · <Num v={c.own_cost} u="₽"/></>}
    {c.links.map((t,i)=><div key={i}><Jump target={t} area={c.id} day={m.day} label="Назначение"/>
    {t.volume==null?' Доступ без объёма':<> <Num v={t.volume} u={m.unit}/> · <Num v={t.cost} u="₽"/></>}</div>)}</div>;
}

function RateMatrix(props:Props&{term:number;line:Line;when:string}){
  const url=props.path.replace(/price$/,'ledger')+'?day='+props.when+'&term='+props.term;
  const {data,error,loading,reload}=useLoad(signal=>detail<Ledger[]>(url,signal),[url]);
  return <><ErrorMessage error={error} retry={reload}/>{loading&&<p role="status">Рассчитываем территории…</p>}
  {data?.[0]&&<Grid {...props} m={data[0]} url={url}/>}</>;
}
function Grid({m,url,line,area,edit}:Props&{m:Ledger;url:string;line:Line}){
  const [search,find]=useState('');
  const [only,filter]=useState('');
  const [physical,show]=useState(true);
  const [pick,select]=useState({area:area||'',row:'Точная стоимость',formula:''});
  const visible=m.columns.filter(c=>(!only||only===c.id)&&c.name.toLowerCase().includes(search.trim().toLowerCase()));
  const query=visible.length&&visible.length!==m.columns.length?url+visible.map(c=>'&selected='+encodeURIComponent(c.id)).join(''):'';
  const batch=useLoad(signal=>query?detail<Ledger[]>(query,signal):Promise.resolve(undefined),[query]);
  const subset=query?batch.data?.[0]?.subset:m.total;
  const selected=visible.find(c=>c.id===pick.area);
  const app=m.application,b=m.balance;
  const scroll=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    const box=scroll.current;
    const target=box?.querySelector<HTMLElement>('th button[aria-pressed=true]');
    if(box&&target&&area)box.scrollLeft=Math.max(0,target.getBoundingClientRect().left-box.getBoundingClientRect().left-210);
  },[area]);
  const unit=m.unit;
  const applicationRows=app?[
    ['База по приложению',unit,app.base],['Объём по приложению',unit,app.volume],
    ['Разница объёма',unit,app.diff],['Стоимость до округления','₽',app.raw],
    ['Стоимость по приложению','₽',app.amount],['Эффект округления базы','₽',app.effect]
  ]:[];
  const ops=[...new Map(m.columns.flatMap(c=>c.parts.map(p=>[p.op,p] as const))).values()];
  const rows:React.ReactNode[]=[];
  function row(title:string,u:string,value:(c:Column)=>N|undefined,formula:(c:Column)=>string,
    total?:(s:Sum)=>N|undefined,factor?:N){
    const showNum=(v?:N)=>v==null?'—':v.includes('/')?<span title={v}>≈ {n(v,5)}</span>:exact(v);
    rows.push(<tr key={rows.length}><th scope="row">{title}<small>{u}{factor!=null?' · × '+exact(factor):''}</small></th>
      {visible.map(c=><td key={c.id}><button type="button" aria-pressed={pick.area===c.id&&pick.row===title}
        onClick={()=>select({area:c.id,row:title,formula:value(c)==null?'Нет исходного значения':formula(c)+' = '+exact(value(c))+' '+u})}>{showNum(value(c))}</button></td>)}
      {[subset,m.total].map((s,i)=><td key={i}>{total&&s?<details><summary>{showNum(total(s))}</summary>
        {(i?m.columns:visible).map(value).filter(v=>v!=null).map(exact).join(' + ')} {u}</details>:'—'}</td>)}</tr>);
  }
  if(physical)for(const p of ops){
    const part=(c:Column)=>c.parts.find(t=>t.op===p.op);
    row(p.name,p.unit,c=>part(c)?.value,c=>'Первичный ОП · '+c.name,s=>s.physical[p.op]?.value,p.factor);
    row('↳ Вклад · '+p.name,unit,c=>part(c)?.contribution,c=>exact(part(c)?.value)+' × '+exact(p.factor),s=>s.physical[p.op]?.contribution);
  }
  const metric=(title:string,u:string,k:Metric,f:(c:Column)=>string)=>row(title,u,c=>c[k],f,s=>s[k]);
  metric('База за раз',unit,'base',c=>c.parts.filter(t=>t.value!=null).map(t=>exact(t.contribution)).join(' + '));
  row('Кратность','раз',()=>m.multiple,()=> 'Условия позиции МК');
  metric(app?'Доступно по МК':'Объём этапа',unit,'available',c=>exact(c.base)+' × '+exact(m.multiple));
  if(app)metric('Передано по МК',unit,'volume',c=>c.methods.map(x=>methodName[x]).join(', ')+' из '+exact(c.available));
  else metric('Своими силами',unit,'own',c=>[exact(c.available),...c.links.filter(t=>t.volume!=null).map(t=>exact(t.volume))].join(' − '));
  row('Тариф МК','₽/'+unit,()=>m.source_tariff,()=> 'РЦ № '+m.source_position);
  if(app){
    metric('В ценах МК','₽','original',c=>exact(c.volume)+' × '+exact(m.source_tariff));
    row('Коэффициент субподряда','доля',()=>m.coefficient,()=> 'По приложению');
    row('Расчётный тариф','₽/'+unit,()=>m.raw_tariff,()=>exact(m.source_tariff)+' × '+exact(m.coefficient));
    row('Предложенный тариф','₽/'+unit,()=>m.proposed,()=> 'До копеек от '+exact(m.raw_tariff));
    row('Тариф договора','₽/'+unit,()=>m.tariff,()=> 'Утверждённое значение');
  }
  metric('Точная стоимость','₽','cost',c=>exact(c.volume)+' × '+exact(m.tariff));
  metric('До копеек','₽','rounded',c=>'Округление '+exact(c.cost));
  metric('Предложено','₽','proposal',()=>n(b?.control)+' − '+n(b?.rounded));
  metric('После подтверждения · прогноз','₽','forecast',c=>n(c.rounded)+' + '+n(c.proposal??'0'));
  metric('Применено','₽','applied',()=> 'Решение по поправке');
  metric('Действующая сумма','₽','final',c=>n(c.rounded)+' + '+n(c.applied));
  return <section className="rc-ledger">
    {m.columns.length>0&&<>
    <div className="arm2-actions"><strong>Участки · {visible.length} из {m.columns.length}</strong>
      <input type="search" aria-label="Поиск территории" placeholder="Поиск территории" value={search} onChange={e=>find(e.target.value)}/>
      <select aria-label="Участок" value={only} onChange={e=>filter(e.target.value)}><option value="">Все участки</option>
        {m.columns.map(c=><option key={c.id} value={c.id}>{c.name}</option>)}</select>
      {!!ops.length&&<button type="button" onClick={()=>show(!physical)}>{physical?'Свернуть ОП':'Развернуть ОП'}</button>}</div>
    <ErrorMessage error={batch.error} retry={batch.reload}/>
    {!visible.length?<p>Нет участков по фильтру</p>:!ops.length?<div>Только доступ без распределения лимита{visible.map(c=><details key={c.id}><summary>{c.name}</summary><Links m={m} c={c}/></details>)}</div>:<>
      {app&&<p>РЦ МК № {m.source_position} · {m.source.number} · Расшифровка распределения, без подписанной разбивки по участкам</p>}
      <div ref={scroll} className="rc-scroll"><table><thead><tr><th>Показатель</th>
      {visible.map(c=><th key={c.id}><button type="button" aria-pressed={selected===c} onClick={()=>select({area:c.id,row:'Клетки',formula:''})}>{c.name}</button>
      {c.methods.map(k=><small key={k}>{methodName[k]}</small>)}</th>)}
      <th>По выборке</th><th>Вся позиция</th></tr></thead><tbody>{rows}{applicationRows.map(([label,u,v])=><tr key={label}><th>{label}<small>{u}</small></th><td colSpan={visible.length+1}>Только в итоге</td><td>{exact(v)}</td></tr>)}</tbody></table></div>
    </>}
    {selected&&<aside key={selected.id} className="rc-drill"><button type="button" onClick={()=>select({area:'',row:'',formula:''})}>Закрыть детализацию</button>
      <strong> {selected.name} · {pick.row}</strong> · {pick.formula||exact(selected.cost)} · {date(m.day)}
      <Links m={m} c={selected}/>
      {!!selected.parts.length&&<Territories path={sourcePath(m.source)} area={selected.id} term={m.source.term} line={line} when={m.day} edit={app?undefined:edit}/>}
    </aside>}
    </>}
    {b&&<p>Контроль {n(b.control)} − округлённые участки {n(b.rounded)} = {n(b.delta)} ₽ · остаток {n(b.residual)} ₽.
      Последний участок с данными по порядку приложения — {b.last}. {app?'Расчётная детализация. Правка документа не проводится.':''}</p>}
    {m.outgoing.map((t,i)=><div key={i}><Jump target={t} day={m.day} label="Передача по этапу"/> {exact(t.volume)} {unit}</div>)}
    {app&&<><h4>Приложение · только итог позиции</h4>
      <p>Передано {exact(app.distributed)} из {exact(m.accessible)} {unit} × {exact(m.tariff)} ₽ = {exact(app.raw_cost)} ₽ → {n(app.control)} ₽</p>
      <p>База {exact(app.distributed)} ÷ {exact(app.multiple)} = {exact(app.raw_base)} → {exact(app.base)} {unit} × {exact(app.multiple)} = {exact(app.volume)} {unit} × {exact(m.tariff)} = {exact(app.raw)} ₽ → {n(app.amount)} ₽</p>
      <p>Приложение минус распределение · {exact(app.volume)} − {exact(app.distributed)} = {exact(app.diff)} {unit} · {n(app.amount)} − {n(app.control)} = {n(app.effect)} ₽.
        Эффект округления базы остаётся в итоге.</p>
      {!ops.length&&<Jump target={m.source} day={m.day} label={'Лимит этапа · РЦ № '+m.source_position}/>}
      <details><summary>Назначения и источники</summary>{m.assignments.map((t,i)=><p key={i}>{t.area} · {t.role==='TERRITORY_ACCESS'?'Доступ без объёма':methodName[t.method]}
        {t.share&&' × '+t.share}{t.amount&&' · '+exact(t.amount)}{t.limit&&' · лимит '+exact(t.limit)} · {t.source}</p>)}</details>
    </>}
    {m.document?<a target="_blank" rel="noreferrer" href={'/arm2/contract/'+m.source.contract+'/documents/'+m.document}>Основание МК</a>:<small>Основание отсутствует или нет доступа</small>}
  </section>;
}

function TerritoryTree({path,lines,when}:{path:string;lines:Line[];when:string}){
  const days=unique(lines.flatMap(l=>l.periods.map(p=>when||p.start))).sort();
  return <>{days.map(day=><details key={day} open={days.length===1}><summary>Условия на {date(day)}</summary>
    <Lazy><Branches path={path} day={day} lines={lines}/></Lazy></details>)}</>;
}
function Branches({path,day,lines}:{path:string;day:string;lines:Line[]}){
  const url=path.replace(/price$/,'ledger')+'?day='+day;
  const {loading,error,data,reload}=useLoad(signal=>detail<Ledger[]>(url,signal),[url]);
  const matrices=data?.filter(m=>lines.some(l=>l.periods.some(p=>p.id===m.id)))||[];
  return <><ErrorMessage error={error} retry={reload}/>{loading&&<p role="status">Раскрываем назначения…</p>}
  {unique(matrices.map(m=>m.source.contract)).map(id=>{
    const group=matrices.filter(m=>m.source.contract===id);
    const cols=[...new Map(group.flatMap(m=>m.columns.map(c=>[c.id,c] as const))).values()];
    return <details key={id} open><summary>МК · {group[0].source.number} · участков {cols.length}</summary>
      {unique(cols.map(c=>c.territory)).map(t=>{
        const parts=cols.filter(c=>c.territory===t);
        const nodes=parts.map(c=>{
          const items=group.filter(m=>m.columns.some(x=>x.id===c.id));
          const physical=items.find(m=>m.columns.some(x=>x.id===c.id&&x.parts.some(o=>o.value!=null)));
          const ops=[...new Map(items.flatMap(m=>m.columns.find(x=>x.id===c.id)!.parts.map(o=>[o.op,o] as const))).values()];
          return <details key={c.id}><summary>{c.name} · позиций {items.length}</summary>
            {!physical?<p>Нет исходных ОП в этих позициях</p>:<>
              <details><summary>Физические ОП · {ops.length}</summary>{ops.map(o=><div key={o.op}>{o.name} · {exact(o.value)} {o.unit}</div>)}</details>
              <details><summary>Клетки участка</summary><Lazy><CellsOfArea m={physical} id={c.id}/></Lazy></details></>}
            {items.map(m=>{
              const x=m.columns.find(y=>y.id===c.id)!;
              return <div key={m.id} className="rc-branch"><strong>{m.stage_name} · {m.work} · № {m.position}</strong>
                {x.volume==null?' Без территориального объёма':<> · {exact(x.volume)} {m.unit} · <Num v={x.cost} u="₽"/></>}
                <Jump target={m.current} area={x.id} day={day} label="Открыть расчёт"/>
                <Links m={m} c={x}/></div>})}
          </details>});
        return parts.length===1?nodes:<details key={t}><summary>{parts[0].region} · участков {parts.length}</summary>{nodes}</details>;
      })}
      {group.filter(m=>!m.columns.length).map(m=><div key={m.id}>{m.stage_name} · {m.work} · только этап
        <Jump target={m.current} day={day} label="Позиция"/></div>)}
    </details>})}</>;
}
function CellsOfArea({m,id}:{m:Ledger;id:string}){
  const url=sourcePath(m.source).replace(/price$/,'ledger-cells')+'?day='+m.day+'&area='+encodeURIComponent(id);
  const {data,error,reload}=useLoad(signal=>detail<string[]>(url,signal),[url]);
  return <><ErrorMessage error={error} retry={reload}/>{data&&<p>{data.join(' · ')||'Нет разбивки по клеткам'}</p>}</>;
}
