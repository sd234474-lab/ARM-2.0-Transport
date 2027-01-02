import PriceTree from './PriceTree';
import {useState} from 'react';
import {Link} from 'react-router-dom';
import {detail} from './api';
import QuantityMatrix from './QuantityMatrix';
import ContractConditionEditor from './ContractConditionEditor';
import {ErrorMessage, useLoad} from './shared';
import type {Can} from './Workspace';

export const sectionNames = {
  stages: 'Этапы', areas: 'Территории', quantities: 'Объёмы работ', rates: 'Расчёт цены', links: 'Связанные договоры',
};
export type ContractSection = keyof typeof sectionNames;
type Revision = {id: string; version: number; document_date: string | null; effective_from: string | null;
  state: 'DRAFT' | 'APPROVED' | 'HISTORICAL'; basis_kind: 'ORIGINAL' | 'AMENDMENT'};
type Ratio = {numerator: string; denominator: string};
type Row = {id: string; name: string | null; number?: string | null; territory?: string | null; from?: string; to?: string | null;
  area?: string; unit?: string | null; volume?: string | null; value_status?: string; amount?: string; work?: string | null;
  tariff?: string; stage?: string; related_id?: string; initial_position?: string | null; subcontract_position?: string | null};
type Page = {matched: number; items: Row[]};
type RatePart = {area: string; cell: string | null; volume: Ratio; cost: Ratio};
const status = {DRAFT: 'Черновик', APPROVED: 'Утверждена', HISTORICAL: 'Историческая'};
const dateText = (date: string | null | undefined) => date ? date.split('-').reverse().join('.') : '—';
const period = (from?: string, to?: string | null) => [dateText(from), to ? 'до ' + dateText(to) + ' (искл.)' : 'без даты окончания'].join(' · ');
const fraction = (q: Ratio) => q.denominator === '1' ? q.numerator : q.numerator + '/' + q.denominator;
const columns: Record<ContractSection, {label: string; value: (row: Row) => string | null | undefined}[]> = {
  stages: [{label: 'Номер', value: r => r.number}, {label: 'Стоимость, ₽', value: r => r.amount}],
  areas: [{label: 'Территория справочника', value: r => r.territory}],
  quantities: [{label: 'Территория договора', value: r => r.area}, {label: 'Объём', value: r => r.volume},
    {label: 'Единица', value: r => r.unit}],
  rates: [{label: 'Этап', value: r => r.stage}, {label: 'Вид работы', value: r => r.work},
    {label: 'Объём', value: r => r.volume}, {label: 'Единица', value: r => r.unit},
    {label: 'Тариф, ₽', value: r => r.tariff}, {label: 'Стоимость, ₽', value: r => r.amount}],
  links: [{label: 'Позиция контракта', value: r => r.initial_position},
    {label: 'Позиция субподряда', value: r => r.subcontract_position}],
};

export default function ContractBreakdown({base, section, contractVersion, editable, can, changed, subcontract}: {
  base: string; section: ContractSection; contractVersion: number; editable: boolean; can: Can; changed: () => void; subcontract: boolean;
}) {
  const [picked, setPicked] = useState('');
  const [expanded, setExpanded] = useState('');
  const [offset, setOffset] = useState(0);
  const related = section === 'links';
  const needsRevision = !related || subcontract;
  const revisions = useLoad(signal => needsRevision ? detail<Revision[]>(base + '/revisions', signal) : Promise.resolve([]), [base, needsRevision, contractVersion]);
  const revision = picked || revisions.data?.find(row => row.state === 'APPROVED')?.id || revisions.data?.[0]?.id || '';
  const selected = revisions.data?.find(row => row.id === revision);
  const query = section === 'quantities' || section === 'rates' ? '' : related ? base + '/links' : revision ? base + '/revisions/' + revision + '/conditions/' + section : '';
  const data = useLoad(signal => query ? detail<Page>(query + '?offset=' + offset, signal) : Promise.resolve(undefined), [query, offset, contractVersion]);

  return <section aria-label={sectionNames[section]}>
    {needsRevision && !!revisions.data?.length && <label className="arm2-field">Редакция договора<select value={revision}
      onChange={event => {setPicked(event.target.value); setOffset(0); setExpanded('');}}>
      {revisions.data.map(row => <option value={row.id} key={row.id}>
        {row.basis_kind === 'ORIGINAL' ? 'Основной договор' : 'Соглашение'} · {dateText(row.document_date)} · {status[row.state]}
      </option>)}
    </select></label>}
    <ErrorMessage error={data.error || revisions.error} retry={data.error ? data.reload : revisions.reload}/>
    {(revisions.loading || data.loading) && <p role="status">Загружаем сведения…</p>}
    {!related && revisions.data?.length === 0 && <p>Добавьте редакцию во вкладке «Соглашения».</p>}
    {data.data?.items.length === 0 && <p>Записей пока нет.</p>}
    {editable && selected?.state === 'DRAFT' && (section !== 'links' || subcontract) &&
      <ContractConditionEditor key={revision + section} base={base} revision={revision} revisionVersion={selected.version}
        contractVersion={contractVersion} section={section} can={can} changed={changed} subcontract={subcontract}
        amendment={selected.basis_kind === 'AMENDMENT'}/>}
    {section === 'rates' && selected && <PriceTree key={revision+contractVersion} path={base+'/revisions/'+revision+'/price'}
      edit={editable&&selected.state==='DRAFT'?{version:selected.version,contract:contractVersion,approve:can('arm2_contract_approve'),changed}:undefined}/>}
    {section === 'quantities' && selected && <QuantityMatrix key={revision + ':' + contractVersion}
      path={base + '/revisions/' + revision + '/matrix'} initial={selected.effective_from ?? ''}
      label={[selected.basis_kind === 'ORIGINAL' ? 'Основной договор' : 'Соглашение', dateText(selected.document_date),
        status[selected.state]].join(' · ')}/>}
    {!!data.data?.items.length && <div className="arm2-table arm2-catalog-table"><table>
      <thead><tr><th>Название</th>{columns[section].map(col => <th key={col.label}>{col.label}</th>)}
        {!related && <th>Применимость</th>}{section === 'stages' && <th>Детализация</th>}</tr></thead>
      <tbody>{data.data.items.map((row, index) => <tr key={row.id + ':' + index}>
        <td>{row.related_id ? <Link to={'/arm2/contract/' + row.related_id}>{[row.number, row.name].filter(Boolean).join(' · ') || 'Договор без названия'}</Link>
          : row.name ?? 'Название недоступно'}</td>
        {columns[section].map(col => <td key={col.label}>{col.value(row) ?? '—'}</td>)}
        {!related && <td>{period(row.from, row.to)}</td>}
        {section === 'stages' && <td><button type="button" aria-expanded={expanded === row.number}
          onClick={() => setExpanded(expanded === row.number ? '' : row.number??'')}>Разбивка расчёта</button></td>}
      </tr>)}</tbody>
    </table></div>}
    {!!expanded && section === 'stages' && <PriceTree key={expanded+revision} path={base+'/revisions/'+revision+'/price'} stage={expanded}/>}
    {data.data && (offset > 0 || data.data.matched > 50) && <div className="arm2-actions">
      <button type="button" disabled={!offset} onClick={() => {setExpanded(''); setOffset(offset - 50);}}>Предыдущая страница</button>
      <button type="button" disabled={offset + 50 >= data.data.matched}
        onClick={() => {setExpanded(''); setOffset(offset + 50);}}>Следующая страница</button>
    </div>}
  </section>;
}
