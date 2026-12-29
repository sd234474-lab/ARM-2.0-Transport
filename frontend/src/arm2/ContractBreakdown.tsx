import {useState} from 'react';
import {Link} from 'react-router-dom';
import {detail} from './api';
import ContractConditionEditor from './ContractConditionEditor';
import {ErrorMessage, useLoad} from './shared';
import type {Can} from './Workspace';

export const sectionNames = {
  stages: 'Этапы', areas: 'Территории', quantities: 'Объёмы работ', rates: 'Расчётные строки', links: 'Связанные договоры',
};
export type ContractSection = keyof typeof sectionNames;
type Revision = {id: string; version: number; document_date: string | null; effective_from: string | null;
  state: 'DRAFT' | 'APPROVED' | 'HISTORICAL'; basis_kind: 'ORIGINAL' | 'AMENDMENT'};
type CellVersion = {id: string; from: string; to: string | null; state: Revision['state']; coverage: 'COMPLETE' | 'INCOMPLETE';
  certainty: 'CONDITIONAL' | 'REFINED' | 'PASSPORT'; territory: string | null};
type Ratio = {numerator: string; denominator: string};
type CellDetail = {items: Record<string, Ratio>; cell_names?: Record<string, string>; basis: Ratio; remaining: Ratio};
type Row = {id: string; name: string | null; number?: string | null; territory?: string | null; from?: string; to?: string | null;
  area?: string; unit?: string | null; volume?: string | null; value_status?: string; amount?: string; work?: string | null;
  tariff?: string; stage?: string; related_id?: string; initial_position?: string | null; subcontract_position?: string | null};
type Page = {matched: number; items: Row[]};
const status = {DRAFT: 'Черновик', APPROVED: 'Утверждена', HISTORICAL: 'Историческая'};
const certainty = {CONDITIONAL: 'Условное', REFINED: 'Уточнённое', PASSPORT: 'Паспорт'};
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
  const query = related ? base + '/links' : revision ? base + '/revisions/' + revision + '/conditions/' + section : '';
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
        contractVersion={contractVersion} section={section} can={can} changed={changed} subcontract={subcontract}/>}
    {!!data.data?.items.length && <div className="arm2-table arm2-catalog-table"><table>
      <thead><tr><th>Название</th>{columns[section].map(col => <th key={col.label}>{col.label}</th>)}
        {!related && <th>Применимость</th>}{section === 'quantities' && <th>Детализация</th>}</tr></thead>
      <tbody>{data.data.items.map((row, index) => <tr key={row.id + ':' + index}>
        <td>{row.related_id ? <Link to={'/arm2/contract/' + row.related_id}>{[row.number, row.name].filter(Boolean).join(' · ') || 'Договор без названия'}</Link>
          : row.name ?? 'Название недоступно'}</td>
        {columns[section].map(col => <td key={col.label}>{col.value(row) ?? '—'}</td>)}
        {!related && <td>{period(row.from, row.to)}</td>}
        {section === 'quantities' && <td><button type="button" aria-expanded={expanded === row.id}
          onClick={() => setExpanded(expanded === row.id ? '' : row.id)}>Распределение по клеткам</button></td>}
      </tr>)}</tbody>
    </table></div>}
    {!!expanded && <CellDistributions key={expanded} base={base} op={expanded}/>}
    {data.data && (offset > 0 || data.data.matched > 50) && <div className="arm2-actions">
      <button type="button" disabled={!offset} onClick={() => {setExpanded(''); setOffset(offset - 50);}}>Предыдущая страница</button>
      <button type="button" disabled={offset + 50 >= data.data.matched}
        onClick={() => {setExpanded(''); setOffset(offset + 50);}}>Следующая страница</button>
    </div>}
  </section>;
}

function CellDistributions({base, op}: {base: string; op: string}) {
  const [selected, setSelected] = useState('');
  const versions = useLoad(signal => detail<CellVersion[]>(base + '/physical-work/' + op + '/cell-versions', signal), [base, op]);
  const parts = useLoad(signal => selected ? detail<CellDetail>(base + '/cell-versions/' + selected, signal)
    : Promise.resolve(undefined), [base, selected]);
  return <section aria-label="Распределение по клеткам">
    <ErrorMessage error={versions.error || parts.error} retry={versions.error ? versions.reload : parts.reload}/>
    {(versions.loading || parts.loading) && <p role="status">Загружаем распределение…</p>}
    {versions.data?.length === 0 && <p>Распределений пока нет.</p>}
    {!!versions.data?.length && <label className="arm2-field">Версия распределения<select value={selected}
      onChange={event => setSelected(event.target.value)}>
      <option value="">Выберите версию</option>
      {versions.data.map(row => <option key={row.id} value={row.id}>
        {row.territory ?? 'Территория недоступна'} · {period(row.from, row.to)} · {status[row.state]} · {certainty[row.certainty]}
      </option>)}
    </select></label>}
    {parts.data && <><p>Исходный объём {fraction(parts.data.basis)} · Нераспределённый остаток {fraction(parts.data.remaining)}</p>
      <ul>{Object.entries(parts.data.items).map(([id, value]) => <li key={id}>{parts.data?.cell_names?.[id] ?? 'Клетка недоступна'} · {fraction(value)}</li>)}</ul>
    </>}
  </section>;
}
