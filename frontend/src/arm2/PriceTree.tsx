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
type Line={area:N;id:number;rc:string;position:string;name:string;work:string;method:string;unit:string;source:string;error:N;
  raw_base:N;raw_cost:N;basis:Comparison;amount:Comparison;volume:Comparison;tariff:string;multiple:N;proportion:N;scales:(number|null)[];
  formula:{name:string;unit:string;value:N;factor:string;contribution:N;subtract:boolean;rc:N}[];
  match:boolean;editable:boolean;balance?:Correction;sub?:Sub;periods:{start:string;end:string;id:number;sub?:Sub}[]};
type Stage={number:string;name:string;start:string;end:string;amount:Comparison;match:boolean;lines:Line[]};
type Report={amount:Comparison;stages:Stage[];match:boolean};
type Parts={areas:{id:string;name:string;base:N;amount:N;parts:{id:string;op:string;name:string;unit:string;source:N;value:N;factor:string;
  contribution:N;version?:{from:string;to:N;certainty:string;method:string};origin:N;remaining?:string}[]}[];
  complete:boolean;cells:{name:string;id:string;base:string;percent:N;items:{name:string;physical:string;factor:string;share:N;value:string}[]}[];
  estimate?:{base:string;volume:string;percent:N;cost:string}};
type Props={path:string;focus?:number;stage?:string;day?:string;area?:string;edit?:{version:number;contract:number;approve:boolean;changed:()=>void}};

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
const exact=(v?:N)=>v?.replace('.',',')??'—';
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
  const data=useLoad(signal=>detail<Report>(path,signal),[path,edit?.version]);
  const [search,find]=useState('');
  const [filter,setFilter]=useState(stage??'');
  const [work,setWork]=useState('');
  const [when,setDay]=useState(day??'');
  const all=data.data?.stages.flatMap(s=>s.lines)??[];
  const hit=(r:Line)=>!focus||r.periods.some(p=>p.id===focus);
  const visible=(r:Line)=>hit(r)&&(!work||work===r.work)&&(!when||r.periods.some(p=>p.start<=when&&when<p.end))&&
        [r.name,r.position,r.work].join(' ').toLowerCase().includes(search.trim().toLowerCase());
  return <div className="rc-tree">
    <ErrorMessage error={data.error} retry={data.reload}/>
    {data.loading?<p role="status">Рассчитываем стоимость…</p>:data.data&&<>
    <Summary {...data.data}/>
    {!focus&&<div className="arm2-actions">
      <input type="search" aria-label="Поиск позиции" placeholder="Номер, вид работы, позиция" value={search} onChange={e=>find(e.target.value)}/>
      <select aria-label="Этап расчёта" value={filter} onChange={e=>setFilter(e.target.value)}><option value="">Все этапы</option>
      {data.data.stages.map(s=><option key={s.number} value={s.number}>{s.name}</option>)}</select>
      <select aria-label="Вид работы" value={work} onChange={e=>setWork(e.target.value)}><option value="">Все работы</option>
      {unique(all.map(r=>r.work)).map(w=><option key={w}>{w}</option>)}</select>
      <label>На дату <input type="date" value={when} onChange={e=>setDay(e.target.value)}/></label>
    </div>}
    {data.data.stages.map(s=>{
      if(filter&&filter!==s.number)return null;
      const lines=s.lines.filter(visible);
      if(!lines.length)return null;
      return <details key={s.number} open={!!(focus||filter||work||search)}>
        <summary>{s.name} · {date(s.start)} — до {date(s.end)} · Позиций {lines.length} из {s.lines.length}
          <b><Num v={s.amount.calc} u="₽"/> · {s.match?'Сверено':'Проверить'}</b></summary>
        <Summary {...s}/>
        {unique(lines.map(l=>l.work)).map(w=><details key={w} open={!!(focus||work||search)}>
          <summary>{w} · {lines.filter(l=>l.work===w).length}</summary>
          {lines.filter(l=>l.work===w).map(r=><details key={r.id} open={!!focus}>
            <summary>№ {r.position} · {r.name}<b data-bad={!r.match}><Num v={r.amount.calc} u="₽"/> · {r.match?'Сверено':'Проверить'}</b></summary>
            <Position {...props} line={r} day={when} all={all}/>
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
    <label>Период <select value={p.start} onChange={e=>select(e.target.value)}>{r.periods.map(x=>
      <option key={x.start} value={x.start}>{date(x.start)} — до {date(x.end)} (искл.)</option>)}</select></label>
    <p>Основание · {r.source} · {r.area??"Весь применимый период позиции"}</p>
    {r.error&&<p role="alert">{r.error}</p>}
    {sub?<section><h4>{sub.name} · муниципальный контракт</h4>
      <p>Передано {exact(sub.assigned)} {r.unit} · {sub.origin}</p>
      {sub.assignments.map((a,i)=><div key={i}>{a.area} · {a.role==='TERRITORY_ACCESS'?'Доступ к территории':'Передача объёма'} · {a.source}
        {a.share&&' · доля '+a.share}{a.amount&&' · объём '+exact(a.amount)}{a.limit&&' · лимит '+exact(a.limit)}</div>)}
      <p>Тариф МК {exact(sub.tariff)} × коэффициент субподряда {exact(sub.coefficient)} → {n(sub.proposed)} ₽ после округления до копеек.
        Тариф договора {exact(r.tariff)} ₽ · разница {n(sub.difference)} ₽</p>
      <details><summary>Исходная позиция МК</summary><Lazy><PriceTree path={'/arm2/contract/'+sub.contract+'/revisions/'+sub.revision+'/price'} focus={sub.term}/></Lazy></details>
    </section>:r.formula.length?<><p>{formula(false)}{r.proportion&&' · доля этапа '+r.proportion}</p>
      <strong>({formula(true)}){r.proportion&&' × '+r.proportion} = {exact(r.raw_base)} {r.unit}</strong>
      {r.formula.map(t=>t.rc&&all.find(x=>x.rc===t.rc)&&<details key={t.rc}><summary>{t.name} · исходный объём</summary>
        <Lazy><PriceTree path={path} focus={all.find(x=>x.rc===t.rc)?.id}/></Lazy></details>)}</>:<p>Прямой объём по документу · {exact(r.raw_base)} {r.unit}</p>}
    <p>{r.multiple?'База за одно выполнение':'База'} {exact(r.basis.calc)} {r.unit}{r.multiple&&' × кратность '+exact(r.multiple)}
      {' → '}{exact(r.volume.calc)} {r.unit} × тариф {exact(r.tariff)} ₽ = {exact(r.raw_cost)} ₽</p>
    <small>Округление до ближайшего, половины вверх · {r.scales.map((s,i)=>['база','объём','стоимость'][i]+' — '+(s==null?'без округления':s+' зн.')).join(' · ')}</small>
    <table><thead><tr><th>Показатель</th><th>Расчёт АРМ</th><th>По документу</th><th>Разница</th></tr></thead>
    <tbody>{[r.basis,r.volume,r.amount].map((v,i)=><tr key={i}><th>{['База','Объём этапа','Стоимость'][i]}, {i===2?'₽':r.unit}</th>
      <td>{exact(v.calc)}</td><td>{v.signed===null?'Не указано':exact(v.signed)}</td><td>{exact(v.delta)}</td></tr>)}</tbody></table>
    {r.balance&&<Balance b={r.balance} line={r} path={path} edit={edit}/>}
    {edit&&r.editable&&<Edit line={r} path={path} edit={edit}/>}
    {!!r.formula.length&&!sub&&<Lazy><Territories {...props} key={p.start} line={r} term={p.id} when={day&&p.start<=day&&day<p.end?day:p.start}/></Lazy>}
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
  const [id,pick]=useState(area??'');
  const [chosen,set]=useState<string[]>([]);
  const [ops,choose]=useState<string[]>([]);
  const [stage,mode]=useState(false);
  const query=new URLSearchParams({day:when,stage:String(stage)});
  if(id)query.set('area',id);
  chosen.forEach(c=>query.append('chosen',c));
  ops.forEach(o=>query.append('components',o));
  const url=path+'/'+term+'?'+query;
  const {loading,error,reload,data}=useLoad(signal=>detail<Parts>(url,signal),[url]);
  const a=data?.areas.find(x=>x.id===id);
  const e=data?.estimate;
  const [focus,open]=useState('');
  return <>
    <ErrorMessage error={error} retry={reload}/>
    {loading&&<p role="status">Расчёт по территории…</p>}
    {!!data?.areas.length&&<label>Территория <select value={id} onChange={event=>{pick(event.target.value);set([]);choose([]);open('')}}>
      <option value="">Выберите участок</option>{data.areas.map(x=><option key={x.id} value={x.id}>{x.name} · {n(x.base)} {line.unit}</option>)}</select></label>}
    {a&&data&&<>
      <h4>{a.name} · база <Num v={a.base} u={line.unit}/> · до округления {exact(a.amount)} ₽</h4>
      <table><thead><tr><th>Состав ОП</th><th>Физический объём</th><th>Коэффициент</th><th>Вклад</th><th>Источник</th></tr></thead>
      <tbody>{a.parts.map(t=><tr key={t.op}><td>
        <input aria-label={'Учесть '+t.name} type="checkbox" disabled={t.value==null} checked={ops.includes(t.op)}
          onChange={()=>{choose(toggle(ops,t.op));set([])}}/>
        <button type="button" disabled={!t.id} onClick={()=>open(t.id)}>{t.name}</button></td>
        <td>{t.value==null?'В источнике нет значения':exact(t.value)+' '+t.unit}</td><td>{exact(t.factor)}</td>
        <td>{exact(t.contribution)}</td><td>{t.source}
          {t.version&&<small>{t.version.certainty==='CONDITIONAL'?'Условное':'Уточнённое'} · с {date(t.version.from)} · {t.origin}</small>}
          {t.remaining&&<small>Остаток {exact(t.remaining)}</small>}</td></tr>)}</tbody></table>
      {focus&&<div><button type="button" onClick={()=>open('')}>Вернуться к расчёту</button>
        <QuantityMatrix key={focus} focus={focus} initial={when} label={a.name} path={path.replace(/price$/,'matrix')}/>
        {edit&&<Edit line={line} op={focus} path={path} edit={edit}/>}</div>}
      <div className="arm2-actions"><strong>Предварительная оценка</strong>
        <select aria-label="Режим оценки" value={stage?'stage':'once'} onChange={ev=>mode(ev.target.value==='stage')}>
          <option value="once">За один раз</option><option value="stage">За этап</option></select>
        {!loading&&e&&<><Num v={e.volume} u={line.unit}/><Num v={e.percent} u="%"/><Num v={e.cost} u="₽"/>
          <details><summary>Точно</summary>{exact(e.volume)} {line.unit} · {exact(e.percent)} % · {exact(e.cost)} ₽</details></>}
      </div>
      {!data.complete&&<p>Нет полного распределения по клеткам. Итог по клеткам недоступен.</p>}
      {data.cells.map(c=><div key={c.id} className="rc-cell"><input type="checkbox" aria-label={c.name} disabled={!data.complete}
        checked={chosen.includes(c.id)} onChange={()=>{set(toggle(chosen,c.id));choose([])}}/>
        <details><summary>{c.name} · <Num v={c.base} u={line.unit}/> · <Num v={c.percent} u="%"/></summary>
          {c.items.map((x,i)=><div key={i}>{x.name} · доля {exact(x.share)} · {exact(x.physical)} × {exact(x.factor)} = {exact(x.value)}</div>)}
          Итого {exact(c.base)} {line.unit}</details></div>)}
    </>}
  </>;
}

type Editing={path:string;line:Line;edit:NonNullable<Props['edit']>;op?:string;correction?:Correction};
function Balance({b,line,path,edit}:{b:Correction;line:Line;path:string;edit:Props['edit']}){
  return <details><summary>Балансировка · поправка {n(b.delta)} ₽</summary>
    <p>Точно {exact(b.total)} ₽ · итого до копеек {n(b.control)} ₽ − сумма округлённых частей {n(b.rounded)} ₽ = {n(b.delta)} ₽.
      Отклонение выше сравнивает расчёт с документом.</p>
    {b.possible?<p>{b.name} · {n(b.last)} → {n(b.final)} ₽ · остаток {n(b.residual)} ₽ {b.confirmed?'· Подтверждено':''}</p>:
      <p>Сначала устраните расхождение с документом.</p>}
    {b.history.map(x=><p key={x.time}>{new Date(x.time).toLocaleString('ru-RU')} · Автор {x.author} · {x.confirm?'Принято':'Отменено'} {n(x.delta)} ₽ · {x.reason}</p>)}
    {edit?.approve&&line.editable&&b.possible&&b.delta!=='0'&&<Edit path={path} line={line} edit={edit} correction={b}/>}
  </details>;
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
