import { CatalogRow } from './CatalogRow';
import { CatalogFilters } from './CatalogFilters';
import type { CatalogFilter } from './CatalogFilters';
import { Link, useSearchParams } from 'react-router-dom';
import type { ReactNode } from 'react';
import { catalogs, pageSize, searchPage } from './api';
import type { Kind, RecordData } from './api';
import type { Can } from './Workspace';
import { OwnerPicker, TypePicker } from './Selectors';
import { CatalogHeader, display, ErrorMessage, useLoad } from './shared';
import { VehicleExport } from './BulkVehicles';
import { approvalDecisionLabel } from './model';

export const vehicleFilterKeys = ['q', 'type_id', 'owner_kind', 'owner_id', 'state', 'wialon', 'customer', 'sort', 'direction'];

type FilterFieldsProps = {get: (key: string) => string; change: (values: Record<string, string>) => void};

function SortFields({get, change, options}: FilterFieldsProps & {options: string[][]}) {
  return <>
    <label className="arm2-field">Сортировка<select value={get('sort') || 'name'} onChange={e => change({sort: e.target.value})}>
      {options.map(([value, name]) => <option value={value} key={value}>{name}</option>)}
    </select></label>
    <label className="arm2-field">Порядок<select value={get('direction') || 'asc'} onChange={e => change({direction: e.target.value})}>
      <option value="asc">По возрастанию</option><option value="desc">По убыванию</option>
    </select></label>
  </>;
}

export function CustomerApprovalFilter({get, change}: FilterFieldsProps) {
  return <label className="arm2-field">Решение заказчика<select value={get('customer')} onChange={e => change({customer: e.target.value})}>
    <option value="">Все решения</option><option value="NOT_APPROVED">Не согласовано</option>
    <option value="NO_DECISION">Нет решения</option><option value="PENDING">Ожидает ответа</option>
    <option value="APPROVED">Согласовано</option><option value="REJECTED">Отклонено</option>
  </select></label>;
}

export function VehicleFilterFields({get, change, can, fixedOwner = false, children}: FilterFieldsProps & {
  can: Can; fixedOwner?: boolean; children?: ReactNode;
}) {
  const sorting = [['name', 'Рабочее имя'], ['plate_number', 'Госномер'],
    ...(can('arm2_type_view') ? [['type', 'Тип']] : []),
    ...(can('arm2_cp_view') && can('arm2_org_view') ? [['owner', 'Владелец']] : []),
    ['accounting_state', 'Учётное состояние']];
  return <>
    <label className="arm2-field">Поиск по рабочему имени / госномеру
      <input type="search" value={get('q')} onChange={e => change({q: e.target.value})}/>
    </label>
    <TypePicker label="Фильтр: тип техники" selected={get('type_id')} filter can={can} editable
      change={value => change({type_id: String(value || '')})}/>
    {!fixedOwner && <OwnerPicker label="Фильтр: операционный владелец"
      cp={get('owner_kind') === 'CP' ? get('owner_id') : null} org={get('owner_kind') === 'ORG' ? get('owner_id') : null}
      none unowned={get('owner_kind') === 'NONE'} can={can} editable
      change={(cp, org, empty) => change({owner_kind: empty ? 'NONE' : cp ? 'CP' : org ? 'ORG' : '', owner_id: cp || org || ''})}/>}
    <label className="arm2-field">Учётное состояние<select value={get('state')} onChange={e => change({state: e.target.value})}>
      <option value="ALL">Все</option><option>Действующая</option><option>Архивная</option>
    </select></label>
    {children}
    <SortFields get={get} change={change} options={sorting}/>
  </>;
}

export function plateLabel(value: unknown): string {
  const text = String(value || '');
  return text.replace(/^([АВЕКМНОРСТУХ])(\d{3})([АВЕКМНОРСТУХ]{2})(\d{2,3})$/, '$1 $2 $3 $4').replace(/^(\d{4})([АВЕКМНОРСТУХ]{2})(\d{2})$/, '$1 $2 $3') || 'Не заполнено';
}
export function VehicleTable({rows, action, catalog = false, customerApproval = false}: {
  catalog?: boolean; customerApproval?: boolean; rows: RecordData[]; action?: (row:RecordData)=>ReactNode;
}) {
  const Row = catalog ? CatalogRow : 'tr';
  return <div className={catalog ? 'arm2-table arm2-catalog-table' : 'arm2-table'}><table>
    <thead><tr><th>Рабочее имя</th><th>Госномер</th><th>Тип</th><th>Операционный владелец</th><th>Учётное состояние</th>
      {customerApproval && <th>Решение заказчика</th>}</tr></thead>
    <tbody>{rows.map(row => <Row key={row.id}>
      <td><Link to={`/arm2/veh/${encodeURIComponent(row.id)}`}>{row.name}</Link>{action?.(row)}</td>
      <td className={catalog ? 'arm2-catalog-emphasis' : undefined}>{plateLabel(row.plate_number)}</td>
      <td>{row.type_id ? row.type_name || 'Текущее назначение недоступно' : 'Не назначен'}</td>
      <td className={catalog && (row.owner_cp_id || row.owner_org_id) ? 'arm2-catalog-emphasis' : undefined}>
        {row.owner_cp_id || row.owner_org_id ? `${row.owner_kind === 'ORG' ? 'Организация' : 'Контрагент'} · ${row.owner_name || 'Нет доступа к имени'}` : 'Без владельца'}
      </td><td>{display(row.accounting_state)}</td>
      {customerApproval && <td>{approvalDecisionLabel(row.customer_state)}</td>}
    </Row>)}</tbody>
  </table></div>;
}

export default function SearchCatalog({kind, can, owner, refresh=0, action}: {kind: Exclude<Kind, 'TYPE'>; can: Can; owner?: {kind: 'CP' | 'ORG'; id: string}; refresh?:number; action?:(row:RecordData)=>ReactNode}) {
  const [params, setParams] = useSearchParams();
  // Embedded vehicle table uses distinct URL keys and cannot overwrite a parent form.
  const prefix = owner ? 'veh_' : '';
  const approval = kind === 'VEH' && !owner && can('arm2_document_view');
  const get = (key: string) => key==='state'&&kind==='VEH'&&!owner&&!params.has('state')?'Действующая':params.get(prefix + key) || '';
  const raw = Number(get('offset')), offset = Number.isSafeInteger(raw) && raw >= 0 && raw % pageSize === 0 ? raw : 0;
  const change = (values: Record<string, string>, reset = true) => {const next = new URLSearchParams(params); if (reset) next.delete(prefix + 'offset'); Object.entries(values).forEach(([key, value]) => value ? next.set(prefix + key, value) : next.delete(prefix + key)); setParams(next, {replace: true});};
  const query = new URLSearchParams({limit: String(pageSize), offset: String(offset)});
  const fields = kind === 'VEH' ? vehicleFilterKeys :
    ['q', 'legal_form', 'inn', 'sort', 'direction', ...(kind === 'CP' ? ['party_type'] : [])];
  fields.forEach(key => {if ((key !== 'customer' || approval) && get(key)&&!(key==='state'&&get(key)==='ALL')) query.set(key, get(key));});
  if (owner) {query.set('owner_kind', owner.kind); query.set('owner_id', owner.id);}
  const key = query.toString(), permitted = can(catalogs[kind].permission + '_view');
  const result = useLoad(signal => permitted ? searchPage(catalogs[kind].path, new URLSearchParams(key), signal) : Promise.resolve({items: [], total: 0, matched: 0, limit: pageSize, offset}), [kind, key, permitted, refresh]);
  if (!permitted) return <p>Нет права просмотра техники</p>;
  const counts = result.data?.facets;
  const option = (label: string, field: string, value: string, count: number | undefined): CatalogFilter =>
    ({label, count, active: get(field) === value, select: () => change({[field]: value})});
  const toggle = (label: string, field: string, value: string, count: number | undefined): CatalogFilter => ({
    label, count, active: get(field) === value, select: () => change({[field]: get(field) === value ? '' : value}),
  });
  const quickFilters = kind === 'VEH' ? [
    option('Все состояния', 'state', 'ALL', counts?.all_states),
    option('Действующие', 'state', 'Действующая', counts?.active),
    option('Архивные', 'state', 'Архивная', counts?.archived),
    ...(!owner ? [{...toggle('Без операционного владельца', 'owner_kind', 'NONE', counts?.no_owner ?? result.data?.without_owner),
      select: () => change({owner_kind: get('owner_kind') === 'NONE' ? '' : 'NONE', owner_id: ''})}] : []),
    toggle('Без Wialon ID', 'wialon', 'missing', counts?.no_wialon ?? result.data?.without_wialon),
  ] : [
    ...(kind === 'CP' ? [option('Все категории', 'party_type', '', counts?.all_types),
      option('Физические лица', 'party_type', 'Физическое лицо', counts?.person),
      option('Юридические лица', 'party_type', 'Юридическое лицо', counts?.legal)] : []),
    toggle('Без ИНН', 'inn', 'missing', counts?.no_inn),
  ];
  return <section className="arm2-search-catalog">
    {owner ? <header className="arm2-actions"><h2>Техника</h2></header> : <CatalogHeader title={catalogs[kind].label}>
      {kind === 'VEH' && <VehicleExport query={key}/>}
      {kind === 'VEH' && can('arm2_veh_edit') && <Link to="/arm2/veh/bulk">Загрузить таблицу</Link>}
      {can(catalogs[kind].permission + '_edit') && <Link className="arm2-create" to={`/arm2/${kind.toLowerCase()}/new`}>+ Новая запись</Link>}
    </CatalogHeader>}
    {!owner && <CatalogFilters items={quickFilters}/>}
    {kind === 'VEH' && owner && <div className="arm2-actions"><VehicleExport query={key}/></div>}
    <div className="arm2-grid arm2-filters">{kind === 'VEH'
      ? <VehicleFilterFields can={can} get={get} change={change} fixedOwner={!!owner}>
        {approval && <CustomerApprovalFilter get={get} change={change}/>}
      </VehicleFilterFields>
      : <>
        <label className="arm2-field">Поиск по имени / полному наименованию / ИНН<input type="search" value={get('q')} onChange={e => change({q: e.target.value})}/></label>
        <label className="arm2-field">ОПФ (точное значение)<input value={get('legal_form')} onChange={e => change({legal_form: e.target.value})}/></label>
        <SortFields get={get} change={change} options={ [['name', 'Рабочее имя'], ['full_name', 'Полное наименование'], ['legal_form', 'ОПФ'], ['inn', 'ИНН']] }/>
      </>}
    </div><ErrorMessage error={result.error} retry={result.reload}/>{result.loading && <p role="status">Загружаем список…</p>}{result.data && <><p className="arm2-counts">Найдено: {result.data.matched} · Всего доступно: {result.data.total}</p>{kind === 'VEH' ? <VehicleTable rows={result.data.items} action={action} catalog={!owner} customerApproval={approval}/> : <div className="arm2-table arm2-catalog-table"><table><thead><tr><th>Рабочее имя</th><th>Полное наименование</th><th>Краткое наименование</th><th>ОПФ</th><th>ИНН</th></tr></thead><tbody>{result.data.items.map(row => <CatalogRow key={row.id}><td><Link to={`/arm2/${kind.toLowerCase()}/${encodeURIComponent(row.id)}`}>{row.name}</Link></td><td>{display(row.full_name)}</td><td>{display(row.short_name)}</td><td>{display(row.legal_form)}</td><td>{display(row.inn)}</td></CatalogRow>)}</tbody></table></div>}{result.data.items.length === 0 && <p>По заданным условиям записей нет</p>}<nav className="arm2-actions" aria-label="Страницы"><button type="button" disabled={!offset} onClick={() => change({offset: String(Math.max(0, offset - pageSize))}, false)}>Предыдущая страница</button><span>Страница {offset / pageSize + 1}</span><button type="button" disabled={offset + pageSize >= result.data.matched} onClick={() => change({offset: String(offset + pageSize)}, false)}>Следующая страница</button></nav></>}
    {kind === 'VEH' && <p className="arm2-note">Контроль готовности — отдельная зависимость VEH.R02; учётное состояние его не заменяет.</p>}
  </section>;
}
