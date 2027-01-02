import PriceTree from './PriceTree';
import {useEffect, useRef, useState} from 'react';
import {ApiError} from '../api';
import {detail} from './api';
import {ErrorMessage, useLoad} from './shared';
import './quantityMatrix.css';

type Area = {id: string; name: string};
type Quantity = {id: string; value: string | null; from: string; to: string | null};
type Indicator = {comparison?: {reference: string; delta: string} | null; position: string | null; name: string; unit: string | null; values: Record<string, Quantity>};
type Matrix = {day: string; contract: string; areas: Area[]; rows: Indicator[]};
type Selection = {row: Indicator; column: string; button: HTMLButtonElement};
type Version = {id: string; current: boolean; state: string; method: string; certainty: string; from: string; to: string | null};
type Distribution = {versions: Version[]; selected?: string; source: string; combined: boolean; complete: boolean;
  allocated: string; remaining: string; basis: string; items: {name: string; volume: string; share: string | null}[]};
type Rate = {term?:number;position: string; stage: string; name: string; work: string | null; unit: string | null;
  from: string; to: string | null; factor: string; contribution: string; formula: {name: string; factor: string; subtract: boolean}[];
  method: string; multiple: string; proportion: string | null; volume: string; basis: string | null; tariff: string; amount: string};

const dateText = (date: string) => date.split('-').reverse().join('.');
function period(from: string, to: string | null) {
  const end = to && new Date(Date.parse(to) - 86400000).toISOString().slice(0, 10);
  return dateText(from) + (end ? ' – ' + dateText(end) : ' · без ограничения');
}

// PostgreSQL decimal strings and exact ratios never pass through floating point.
function numberText(value?: string | null): string {
  if (value == null) return '—';
  if (value.startsWith('-')) return '−' + numberText(value.slice(1));
  if (value.includes('/')) {
    const [n, d] = value.split('/').map(BigInt);
    let r = n % d, digits = '';
    while (r && digits.length < 18) {
      digits += String(r * 10n / d);
      r = r * 10n % d;
    }
    return r ? value : numberText(String(n / d) + '.' + digits);
  }
  const [whole, fraction = ''] = value.split('.');
  const tail = fraction.replace(/0+$/, '');
  return BigInt(whole).toLocaleString('ru-RU') + (tail ? ',' + tail : '');
}

function sum(row: Indicator, areas: Area[]) {
  const values = areas.flatMap(a => row.values[a.id]?.value ?? []);
  if (!values.length) return null;
  const scale = Math.max(...values.map(v => v.split('.')[1]?.length ?? 0));
  const digits = values.reduce((total, v) => {
    const [whole, fraction = ''] = v.split('.');
    return total + BigInt(whole + fraction.padEnd(scale, '0'));
  }, 0n).toString().padStart(scale + 1, '0');
  return scale ? digits.slice(0, -scale) + '.' + digits.slice(-scale) : digits;
}

function Failure({error, retry}: {error: unknown; retry: () => void}) {
  if (error instanceof ApiError && error.status === 403) return <p role="alert">Нет доступа к этим сведениям.</p>;
  return <ErrorMessage error={error} retry={retry}/>;
}

export default function QuantityMatrix({path, initial, label, focus,onDay}: {onDay?:(day:string)=>void;focus?:string; path: string; initial: string; label: string}) {
  const [day, setDay] = useState(initial);
  const matrix = useLoad(signal => detail<Matrix>(path + (day ? '?day=' + day : ''), signal), [path, day]);
  return <div className="op-matrix">
    <div className="arm2-actions">
      <label>На дату <input type="date" value={day || matrix.data?.day || ''} onChange={e => {setDay(e.target.value);onDay?.(e.target.value)}}/></label>
      {matrix.data && <strong>Договор № {matrix.data.contract}</strong>}
    </div>
    <Failure error={matrix.error} retry={matrix.reload}/>
    {matrix.loading && <p role="status">Загружаем объёмы…</p>}
    {matrix.data && (matrix.data.rows.length ?
      <Grid focus={focus} key={matrix.data.day} data={matrix.data} path={path} label={label}/> :
      <p>На эту дату собственные объёмные показатели договора не заданы.</p>)}
  </div>;
}

function Grid({data, path, label, focus}: {focus?:string; data: Matrix; path: string; label: string}) {
  const [search, setSearch] = useState('');
  const [hidden, setHidden] = useState<string[]>([]);
  const [pick, choose] = useState<Selection>();
  const scroll = useRef<HTMLDivElement>(null);
  const origin = useRef([0, 0]);
  const {areas, rows} = data;
  const visible = areas.filter(a => !hidden.includes(a.id));
  const filtered = rows.filter(r => (r.position + ' ' + r.name).toLowerCase().includes(search.trim().toLowerCase()));
  useEffect(()=>{
    if(focus) scroll.current?.querySelectorAll<HTMLButtonElement>('button[data-value]').forEach(button=>{
      if(button.dataset.value===focus)button.click();
    });
  },[focus]);
  function close() {
    const button = pick?.button;
    choose(undefined);
    requestAnimationFrame(() => {
      button?.focus({preventScroll: true});
      if (scroll.current) [scroll.current.scrollLeft, scroll.current.scrollTop] = origin.current;
    });
  }
  function field(row: Indicator, column: string, caption: string, value?: string | null) {
    const current = pick?.column === column && pick.row === row;
    return <td key={column} className={column === 'total' ? 'op-total' : ''} data-column={pick?.column === column}>
      <button type="button" data-value={row.values[column]?.id} aria-pressed={current} aria-label={[row.name, caption, value == null ? 'Нет значения' : numberText(value)].join(' · ')}
        onClick={event => {
          if (current) return close();
          const box = scroll.current!;
          origin.current = [box.scrollLeft, box.scrollTop];
          choose({row, column, button: event.currentTarget});
        }}>{numberText(value)}</button>
    </td>;
  }
  return <>
    <div className="op-controls">
      <input type="search" aria-label="Поиск по ОП" placeholder="Номер или название ОП" value={search}
        onChange={e => {choose(undefined); setSearch(e.target.value);}}/>
      <details><summary>Территории · {visible.length} из {areas.length}</summary>
        <div><button type="button" onClick={() => {choose(undefined); setHidden(hidden.length ? [] : areas.map(a => a.id));}}>
          {hidden.length ? 'Выбрать все' : 'Снять выбор'}</button>
          {areas.map(a => <label key={a.id}><input type="checkbox" checked={!hidden.includes(a.id)}
            onChange={e => {choose(undefined); setHidden(e.target.checked ? hidden.filter(id => id !== a.id) : [...hidden, a.id]);}}/>
            {a.name}</label>)}</div>
      </details>
      <button type="button" onClick={() => {choose(undefined); setHidden([]); setSearch('');}}>Сбросить</button>
      <span>Показатели · {filtered.length} из {rows.length}</span>
      <small>— нет значения</small>
    </div>
    {!filtered.length ? <p>Показатели не найдены.</p> : !visible.length ? <p>Выберите территорию.</p> :
      <div className={'op-layout' + (pick ? ' has-panel' : '')}>
        <div className="op-scroll" ref={scroll}>
          <table aria-label="Объёмы по территориям">
            <thead><tr><th scope="col">№ · Показатель · Ед.</th>
              {visible.map(a => <th scope="col" key={a.id} data-column={pick?.column === a.id}>{a.name}</th>)}
              {!!hidden.length && <th scope="col">По выбранным</th>}<th scope="col" className="op-total">Итого</th>
            </tr></thead>
            <tbody>{filtered.map(row => <tr key={Object.values(row.values)[0].id} data-active={pick?.row === row}>
              <th scope="row"><span>{row.position}</span> {row.name} <small>{row.unit ?? 'Нет доступа к единице'}</small></th>
              {visible.map(a => field(row, a.id, a.name, row.values[a.id]?.value))}
              {!!hidden.length && field(row, 'subset', 'По выбранным', sum(row, visible))}
              {field(row, 'total', 'Итого', sum(row, areas))}
            </tr>)}</tbody>
          </table>
        </div>
        {pick && <Panel key={Object.values(pick.row.values)[0].id + pick.column} {...pick} path={path} label={label}
          data={data} visible={visible} close={close}/>}
      </div>}
  </>;
}

function Panel({row, column, button, data, path, label, visible, close}: Selection & {
  data: Matrix; path: string; label: string; visible: Area[]; close: () => void;
}) {
  const [tab, setTab] = useState('cells');
  const panel = useRef<HTMLElement>(null);
  useEffect(() => {
    button.scrollIntoView?.({block: 'nearest', inline: 'nearest'});
    panel.current?.focus({preventScroll: true});
    panel.current?.scrollIntoView?.({block: 'nearest'});
  }, [button]);
  const area = data.areas.find(a => a.id === column);
  const list = column === 'subset' ? visible : data.areas;
  const q = row.values[column];
  const value = area ? q?.value : sum(row, list);
  const unit = row.unit ?? '';
  const query = q && path + '/' + q.id + '/' + tab + '?day=' + data.day;
  return <aside tabIndex={-1} aria-label="Детализация объёма" ref={panel} onKeyDown={e => {if (e.key === 'Escape') close();}}>
    <div className="op-head"><strong>{row.name}</strong><button type="button" onClick={close}>Закрыть</button></div>
    <h3>{area?.name ?? (column === 'subset' ? 'По выбранным' : 'Итого')} · {numberText(value)} {unit}</h3>
    <small>{label} · на {dateText(data.day)}{q && ' · ' + period(q.from, q.to)}</small>
    {!area ? <>
      <h4>Сумма территорий</h4>
      {list.map(a => <div key={a.id} className="op-line">{a.name}<b>{numberText(row.values[a.id]?.value)}</b></div>)}
      {column === 'total' && row.comparison && <p>Итог в условиях {numberText(row.comparison.reference)} {unit}
        · Разница {numberText(row.comparison.delta)} {unit}</p>}
      {value == null && <p>Нет числовых значений.</p>}
    </> : value == null ? <p>Нет значения. Объём на эту дату не указан. Это не ноль.</p> :
      <><div className="arm2-actions">{['cells', 'rates'].map((key, i) => <button key={key} type="button"
        aria-pressed={tab === key} onClick={() => setTab(key)}>{['По клеткам', 'В расчёте цены'][i]}</button>)}</div>
        {tab === 'cells' ? <Cells query={query} unit={unit}/> : <Rates day={data.day} area={column} query={query} value={value} unit={unit}/>}
      </>}
  </aside>;
}

const names: Record<string, string> = {
  REFINED: 'Уточнённая', CONDITIONAL: 'Условная', PASSPORT: 'Паспортная',
  EVEN: 'равные доли', SHARES: 'по долям', PHYSICAL: 'по объёмам',
  HISTORICAL: 'историческая', APPROVED: 'утверждена', DRAFT: 'черновик',
};
function CellVolume({value}: {value: string}) {
  const formatted = numberText(value);
  if (!formatted.includes('/')) return <>{formatted}</>;
  const [n, d] = value.split('/').map(BigInt);
  const rounded = ((n * 200n + d) / (2n * d)).toString().padStart(3, '0');
  return <span title={'Точно · ' + value}>≈ {numberText(rounded.slice(0, -2) + '.' + rounded.slice(-2))}</span>;
}
function Cells({query, unit}: {query: string; unit: string}) {
  const [version, select] = useState('');
  const {loading, error, reload, data} = useLoad(signal => detail<Distribution>(
    query + (version ? '&version_id=' + version : ''), signal), [query, version]);
  if (loading) return <p role="status">Загружаем распределение…</p>;
  if (!data) return <><Failure error={error} retry={reload}/>
    {version && <button type="button" onClick={() => select('')}>К применимой версии</button>}</>;
  if (!data.versions.length) return <p>Распределение не задано.</p>;
  return <>
    <label className="arm2-field">Версия распределения<select value={data.selected ?? ''}
      onChange={event => select(event.target.value)}>
      {!data.versions.some(v => v.current) && <option value="">Нет версии на дату</option>}
      {data.versions.map(v => <option key={v.id} value={v.id}>
        {names[v.certainty]} · {period(v.from, v.to)} · {names[v.state]} · {names[v.method]}{v.current && ' · на дату'}
      </option>)}
    </select></label>
    {!data.selected ? <p>Распределение на эту дату не задано.</p> : <>
      <p>{names[data.versions.find(v => v.id === data.selected)!.method]} · {data.complete ? 'Полное покрытие' : 'Частичное покрытие'} · {data.source}</p>
      {data.combined && <p>Общая база нескольких участков · {numberText(data.basis)} {unit}</p>}
      <table><thead><tr><th>Клетка</th><th>Доля</th><th>Объём, {unit}</th></tr></thead>
        <tbody>{data.items.map((item, i) => <tr key={i}><th scope="row">{item.name}</th>
          <td>{item.share ?? '—'}</td><td><CellVolume value={item.volume}/></td></tr>)}</tbody></table>
      <p>Распределено <b>{numberText(data.allocated)} {unit}</b> · Остаток <b>{numberText(data.remaining)} {unit}</b></p>
    </>}
  </>;
}

function Rates({query, value, unit,day,area}: {day:string;area:string;query: string; value: string; unit: string}) {
  const [picked,pick]=useState<number>();
  const {loading, error, reload, data} = useLoad(signal => detail<Rate[]>(query, signal), [query]);
  return <>
    <Failure error={error} retry={reload}/>
    {loading && <p role="status">Загружаем позиции…</p>}
    {data?.length === 0 && <p>Связанных позиций РЦ нет.</p>}
    {data?.map((rate, index) => {
      const derived = ['PROPORTIONAL_STAGE', 'RESIDUAL_RC'].includes(rate.method);
      return <section key={index}>
        <h4>{rate.stage} · РЦ № {rate.position} · {rate.work}</h4>
        <p>{derived ? 'Через производную базу' : 'Прямое участие'} · физический объём × коэффициент</p>
        <strong>{numberText(value)} {unit} × {numberText(rate.factor)} = {numberText(rate.contribution)} {rate.unit}</strong>
        <p>Вклад в базу расчёта. Объём позиции этапа · {numberText(rate.volume)} {rate.unit}</p>
        <details><summary>Открыть позицию РЦ № {rate.position}</summary>
           {rate.term&&<><button type="button" onClick={()=>pick(picked===rate.term?undefined:rate.term)}>{picked===rate.term?'К показателю':'Полный расчёт позиции'}</button>
          {picked===rate.term&&<PriceTree day={day>=rate.from&&(!rate.to||day<rate.to)?day:rate.from} area={area} focus={picked} path={query.split('/matrix/')[0]+'/price'}/>}</>}
          <p>{rate.name} · {period(rate.from, rate.to)}</p>
          <p>{rate.proportion && '('}{rate.formula.map((term, i) => (i ? term.subtract ? ' − ' : ' + ' : '') +
            term.name + ' × ' + numberText(term.factor)).join('')}
            {rate.proportion && ') × доля этапа ' + rate.proportion}</p>
          <p>База позиции {numberText(rate.basis)} · кратность {numberText(rate.multiple)}</p>
          <p>Тариф {numberText(rate.tariff)} ₽ · Стоимость всей позиции {numberText(rate.amount)} ₽</p>
          <button type="button" onClick={e => {
            const box = e.currentTarget.closest('details')!;
            box.open = false;
            box.querySelector('summary')?.focus();
          }}>Назад к объёму</button>
        </details>
      </section>;
    })}
  </>;
}
