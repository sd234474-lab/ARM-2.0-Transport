import {useState} from 'react';
import {api} from '../api';
import {detail, unitGroups} from './api';
import type {MeasurementGroup} from './api';
import type {ContractSection} from './ContractBreakdown';
import {ErrorMessage, useLoad} from './shared';
import {useDraftCache, useDraftGuard} from './useDraftGuard';
import type {Can} from './Workspace';

type Choice = {id: string; name: string};
type Row = Choice & {unit_id?: string | null; symbol?: string; condition_id?: string};
type Entry = 'stages' | 'areas' | 'rates' | 'quantities' | 'physical-work' | 'allocations';
type Source = {id: number; rate_id: string; name: string; stage: string; number: string | null; tariff: string; from: string};
const decimal = (value: string) => value.replace(',', '.').trim() || null;
const methodNames = {
  SINGLE_OP: 'Один показатель', SUM_OP: 'Сумма показателей', WEIGHTED_SUM_OP: 'Сумма с коэффициентами',
  AREA_OP: 'Показатель территории', DIRECT: 'Прямой объём', PROPORTIONAL_STAGE: 'Доля этапа', RESIDUAL_RC: 'Остаток объёма',
};
const fieldTypes = {
  name: 'Название', number: 'Номер', source_locator: 'Источник в документе',
  valid_from: 'Действует с', valid_to: 'Действует до (не включая)', approved_amount: 'Стоимость этапа, ₽',
  volume: 'Объём по документу', tariff: 'Тариф, ₽', amount: 'Стоимость по документу, ₽', basis: 'Исходный объём',
  multiplicity: 'Кратность', recurrence_text: 'Периодичность', value: 'Объём по территории',
  base_scale: 'Знаков в исходном объёме', volume_scale: 'Знаков в расчётном объёме', money_scale: 'Знаков в стоимости',
  proportion_numerator: 'Числитель доли', proportion_denominator: 'Знаменатель доли',
  coefficient: 'Договорный коэффициент', stage_limit: 'Лимит этапа',
  rounding_delta: 'Разница округления, ₽', rounding_reason: 'Основание разницы округления', area_order: 'Порядок территории',
};
type Field = keyof typeof fieldTypes;
type Operand = {kind: 'op_id' | 'rc_id'; id: string; area_id: string; numerator: string; denominator: string};
type Previous = {id: number | string; name: string; values: Record<string, string | number | null>;
  operands: {op_id: string | null; rc_id: string | null; area_id: string | null; numerator: number; denominator: number}[]};
const blankOperand: Operand = {kind: 'op_id', id: '', area_id: '', numerator: '1', denominator: '1'};

export default function ContractConditionEditor({base, revision, revisionVersion, contractVersion, section, can, changed, subcontract, amendment}: {
  base: string; revision: string; revisionVersion: number; contractVersion: number;
  section: ContractSection; can: Can; changed: () => void; subcontract: boolean; amendment: boolean;
}) {
  const cache = useDraftCache<{entry: Entry; fields: Record<string, string>; operands: Operand[];
    contractVersion: number; revisionVersion: number; previous?: Previous}>();
  const draftKey = base + '/revisions/' + revision + '/conditions/' + section;
  const [parked] = useState(() => cache.get(draftKey));
  const [entry, setEntry] = useState<Entry | undefined>(parked?.entry);
  const [fields, setFields] = useState<Record<string, string>>(parked?.fields ?? {});
  const [operands, setOperands] = useState<Operand[]>(parked?.operands ?? []);
  const [versions, setVersions] = useState({contract_version: parked?.contractVersion ?? contractVersion,
    expected_version: parked?.revisionVersion ?? revisionVersion});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>();
  const [sourceSearch, setSourceSearch] = useState('');
  const [previous, setPrevious] = useState<Previous | undefined>(parked?.previous);
  const clear = () => cache.delete(draftKey);
  const guard = useDraftGuard(Boolean(entry), () => {
    if (entry) cache.set(draftKey, {entry, fields, operands, contractVersion: versions.contract_version,
      revisionVersion: versions.expected_version, previous});
  }, clear);
  const revisionPath = base + '/revisions/' + revision;
  const previousList = useLoad(signal => amendment && entry === section
    ? detail<Previous[]>(revisionPath + '/conditions/' + section + '/previous', signal)
    : Promise.resolve([]), [revisionPath, amendment, entry, section]);
  const needsTerritory = entry === 'areas' && can('arm2_terr_view');
  const needsWork = entry === 'rates' && !subcontract && can('arm2_work_view');
  const needsUnits = entry === 'physical-work' && can('arm2_unit_view');
  const territory = useLoad(signal => needsTerritory ? detail<{items: Choice[]}>('/arm2/territories', signal) : Promise.resolve(undefined), [needsTerritory]);
  const works = useLoad(signal => needsWork ? detail<Row[]>('/arm2/works', signal) : Promise.resolve([]), [needsWork]);
  const units = useLoad(signal => needsUnits ? detail<MeasurementGroup[]>(unitGroups, signal) : Promise.resolve([]), [needsUnits]);
  const hasTerms = entry === 'quantities' || entry === 'rates';
  const physical = useLoad(signal => hasTerms ? detail<Choice[]>(base + '/physical-work', signal) : Promise.resolve([]), [base, hasTerms]);
  const areas = useLoad(signal => hasTerms ? detail<{items: Choice[]}>(revisionPath + '/conditions/areas', signal)
    : Promise.resolve(undefined), [revisionPath, hasTerms]);
  const stages = useLoad(signal => entry === 'rates' ? detail<{items: Choice[]}>(revisionPath + '/conditions/stages', signal)
    : Promise.resolve(undefined), [revisionPath, entry]);
  const rates = useLoad(signal => entry === 'rates' || entry === 'allocations' ? detail<{items: Choice[]}>(revisionPath + '/conditions/rates', signal)
    : Promise.resolve(undefined), [revisionPath, entry]);
  const sources = useLoad(signal => subcontract && (entry === 'rates' || entry === 'allocations')
    ? detail<Source[]>(base + '/sources?' + new URLSearchParams({q: sourceSearch}), signal)
    : Promise.resolve([]), [base, subcontract, entry, sourceSearch]);
  const fail = error || previousList.error || territory.error || works.error || units.error || physical.error || areas.error || stages.error || rates.error || sources.error;
  const number = (key: string) => fields[key] ? Number(fields[key]) : null;
  const set = (key: string, value: string) => setFields(current => ({...current, [key]: value}));
  const begin = (next: Entry) => {
    setPrevious(undefined);
    setFields({method: 'DIRECT', scope: 'STAGE', value_status: 'VALUE', transfer: 'FULL'});
    setOperands([]);
    setError(undefined);
    setVersions({contract_version: contractVersion, expected_version: revisionVersion});
    setEntry(next);
  };
  const pickPrevious = (id: string) => {
    const row = previousList.data?.find(option => String(option.id) === id);
    if (!row) {
      if (entry) begin(entry);
      return;
    }
    setPrevious(row);
    const values = Object.fromEntries(Object.entries(row.values).map(([field, value]) => [field, String(value ?? '')]));
    setFields({...values, scope: values.scope_level || 'STAGE', value_status: values.status || 'VALUE',
      source_term: values.source_mk_term_id || '', source_locator: '', name: row.name});
    setOperands(row.operands.map(term => ({
      kind: term.op_id ? 'op_id' : 'rc_id', id: term.op_id || term.rc_id || '', area_id: term.area_id || '',
      numerator: String(term.numerator), denominator: String(term.denominator),
    })));
  };
  const date = ['valid_from', 'valid_to'];
  const field = (key: Field, required = false) => <label key={key} className="arm2-field">{fieldTypes[key]}
    <input required={required} type={date.includes(key) ? 'date' : 'text'} value={fields[key] ?? ''}
      onChange={event => set(key, event.target.value)}/></label>;
  const picker = (key: string, label: string, options: Choice[], required = true) => <label className="arm2-field">{label}
    <select value={fields[key] ?? ''} required={required} onChange={event => set(key, event.target.value)}>
      <option value="">Выберите значение</option>{dedup(options).map(row => <option value={row.id} key={row.id}>{row.name}</option>)}
    </select></label>;

  const save = async () => {
    if (entry === 'physical-work') {
      await api(base + '/physical-work', 'POST', {contract_version: versions.contract_version, name: fields.name, unit_id: fields.unit_id});
      return;
    }
    const dates = {valid_from: fields.valid_from, valid_to: fields.valid_to || null, source_locator: fields.source_locator};
    const replace = previous ? {supersedes_id: previous.id} : {};
    if (entry === 'stages') {
      await api(revisionPath + '/conditions', 'POST', {...versions, group: entry,
        identity: previous ? undefined : {name: fields.name, number: fields.number},
        values: {...dates, ...replace, ...(previous ? {stage_id: previous.values.stage_id} : {}),
          approved_amount: decimal(fields.approved_amount)}});
    } else if (entry === 'areas') {
      await api(revisionPath + '/conditions', 'POST', {...versions, group: entry,
        identity: previous ? undefined : {source_name: fields.name, source_locator: fields.source_locator, territory_id: fields.territory_id},
        values: {...dates, ...replace, ...(previous ? {area_id: previous.values.area_id} : {})}});
    } else if (entry === 'quantities') {
      await api(revisionPath + '/conditions', 'POST', {...versions, group: entry,
        values: {...dates, op_id: previous?.values.op_id ?? fields.op_id, area_id: previous?.values.area_id ?? fields.area_id, status: fields.value_status,
          value: fields.value_status === 'MISSING' ? null : fields.value_status === 'EXPLICIT_ZERO' ? '0' : decimal(fields.value),
          printed_total: previous?.values.printed_total ?? null, supersedes_id: previous?.id ?? null}});
    } else if (entry === 'rates') {
      const work = works.data?.find(row => row.id === fields.work_id);
      const source = sources.data?.find(row => String(row.id) === fields.source_term);
      if (subcontract && !source && !previous?.values.source_mk_term_id) throw Error('Выберите исходную строку муниципального контракта');
      await api(revisionPath + '/conditions', 'POST', {...versions, group: entry,
        identity: previous ? undefined : {stage_id: fields.stage_id, position: fields.number || null, source_mk_rc_id: source?.rate_id || null},
        values: {...dates, ...replace, ...(previous ? {rc_id: previous.values.rc_id} : {}),
          name: fields.name, work_id: subcontract ? null : fields.work_id,
          unit_id: work?.unit_id || (fields.work_id === previous?.values.work_id ? previous?.values.unit_id : null) || null,
          source_mk_term_id: source?.id ?? previous?.values.source_mk_term_id ?? null,
          coefficient: fields.coefficient ? decimal(fields.coefficient) : null,
          method: fields.method, scope_level: fields.scope, area_id: fields.area_id || null, volume: fields.volume ? decimal(fields.volume) : null,
          tariff: decimal(fields.tariff), amount: fields.amount ? decimal(fields.amount) : null, basis: fields.basis ? decimal(fields.basis) : null,
          multiplicity: fields.multiplicity ? decimal(fields.multiplicity) : null, recurrence_text: fields.recurrence_text || null,
          base_scale: number('base_scale'), volume_scale: number('volume_scale'), money_scale: number('money_scale'),
          rounding_delta: fields.rounding_delta ? decimal(fields.rounding_delta) : null,
          rounding_reason: fields.rounding_reason || null, area_order: number('area_order'),
          proportion_numerator: number('proportion_numerator'), proportion_denominator: number('proportion_denominator')},
        operands: operands.map(operand => ({op_id: operand.kind === 'op_id' ? operand.id : null,
          rc_id: operand.kind === 'rc_id' ? operand.id : null, area_id: operand.area_id || null,
          numerator: Number(operand.numerator), denominator: Number(operand.denominator)}))});
    } else if (entry === 'allocations') {
      const source = sources.data?.find(row => String(row.id) === fields.source_term);
      if (!source) throw Error('Выберите исходную строку муниципального контракта');
      await api(revisionPath + '/conditions', 'POST', {...versions, group: entry,
        identity: {source_mk_rc_id: source.rate_id, sub_rc_id: fields.sub_rc_id},
        values: {...dates, transfer_method: fields.transfer, role: 'QUANTIFIED_TRANSFER',
          amount: fields.transfer === 'FIXED' ? decimal(fields.amount) : null,
          numerator: fields.transfer === 'SHARE' ? number('proportion_numerator') : null,
          denominator: fields.transfer === 'SHARE' ? number('proportion_denominator') : null,
          stage_limit: fields.stage_limit ? decimal(fields.stage_limit) : null}});
    }
  };

  if (!entry) return <div className="arm2-actions">
    <button className="arm2-create" type="button" onClick={() => begin(section === 'links' ? 'allocations' : section)}>
      {section === 'links' ? 'Добавить передачу работ' : 'Добавить условие'}
    </button>
    {section === 'quantities' && <button type="button" onClick={() => begin('physical-work')}>Новый физический показатель</button>}
  </div>;
  const setOperand = (index: number, patch: Partial<Operand>) => setOperands(current =>
    current.map((item, position) => position === index ? {...item, ...patch} : item));
  return <form onSubmit={event => {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(undefined);
    void save().then(() => {clear(); guard.current = false; setEntry(undefined); changed();}).catch(setError).finally(() => setBusy(false));
  }}>
    <ErrorMessage error={fail}/>
    <fieldset disabled={busy} className="arm2-grid">
      {amendment && entry === section && <label className="arm2-field">Что меняется
        <select value={previous ? String(previous.id) : ''} onChange={event => pickPrevious(event.target.value)}>
          <option value="">Добавляется новое условие</option>
          {previousList.data?.map(row => <option key={row.id} value={String(row.id)}>
            {row.name} · {row.values.valid_from}{row.values.valid_to ? ' — ' + row.values.valid_to : ''}
          </option>)}
        </select>
      </label>}
      {entry !== 'quantities' && entry !== 'allocations' && (!previous || entry === 'rates') && field('name', true)}
      {entry !== 'physical-work' && <>{field('source_locator', true)}{field('valid_from', true)}{field('valid_to')}</>}
      {entry === 'stages' && <>{!previous && field('number', true)}{field('approved_amount', true)}</>}
      {entry === 'areas' && !previous && picker('territory_id', 'Территория справочника', territory.data?.items ?? [])}
      {entry === 'physical-work' && picker('unit_id', 'Единица измерения',
        (units.data ?? []).flatMap(group => group.units.map(unit => ({id: unit.id, name: unit.name + ' · ' + unit.symbol}))))}
      {entry === 'quantities' && <>
        {!previous && picker('op_id', 'Физический показатель', physical.data ?? [])}
        {!previous && picker('area_id', 'Территория договора', areas.data?.items ?? [])}
        <label className="arm2-field">Значение<select value={fields.value_status} onChange={event => set('value_status', event.target.value)}>
          <option value="VALUE">Указать объём</option><option value="EXPLICIT_ZERO">Подтвердить ноль</option><option value="MISSING">Нет данных</option>
        </select></label>
        {fields.value_status === 'VALUE' && field('value', true)}
      </>}
      {subcontract && !previous && (entry === 'rates' || entry === 'allocations') && <>
        <label className="arm2-field">Поиск по номеру контракта или названию строки<input maxLength={150}
          value={sourceSearch} onChange={event => {setSourceSearch(event.target.value); set('source_term', '');}}/></label>
        {picker('source_term', 'Исходная расчётная строка', (sources.data ?? []).map(row => ({
          id: String(row.id), name: [row.number, row.stage, row.name, row.from, row.tariff + ' ₽'].filter(Boolean).join(' · '),
        })))}
      </>}
      {entry === 'rates' && <>
        {!previous && <>{field('number')}{picker('stage_id', 'Этап договора', stages.data?.items ?? [])}</>}
        {subcontract ? field('coefficient', true) : picker('work_id', 'Вид работы', (works.data ?? []).filter(row => row.unit_id))}
        {!subcontract && <label className="arm2-field">Способ расчёта<select value={fields.method} onChange={event => {
          set('method', event.target.value);
          if (event.target.value === 'DIRECT') setOperands([]);
        }}>{Object.entries(methodNames).map(([key, title]) => <option value={key} key={key}>{title}</option>)}</select></label>}
        <label className="arm2-field">Уровень детализации<select value={fields.scope} onChange={event => set('scope', event.target.value)}>
          <option value="STAGE">Этап</option><option value="AREA">Территория</option><option value="CELL">Клетки</option>
        </select></label>
        {picker('area_id', 'Территория договора', areas.data?.items ?? [], fields.method === 'AREA_OP')}
        {field('volume')}{field('tariff', true)}{field('amount')}
        {field('basis')}{field('multiplicity')}{field('recurrence_text')}
        {field('base_scale')}{field('volume_scale')}{field('money_scale')}
        {!subcontract && fields.area_id && <>{field('area_order')}</>}
        {fields.method === 'PROPORTIONAL_STAGE' && <>{field('proportion_numerator', true)}{field('proportion_denominator', true)}</>}
      </>}
      {entry === 'allocations' && <>
        {picker('sub_rc_id', 'Расчётная строка субподряда', rates.data?.items ?? [])}
        <label className="arm2-field">Метод передачи<select value={fields.transfer} onChange={event => set('transfer', event.target.value)}>
          <option value="FULL">Весь объём</option><option value="SHARE">Доля объёма</option><option value="FIXED">Фиксированный объём</option>
        </select></label>
        {fields.transfer === 'SHARE' && <>{field('proportion_numerator', true)}{field('proportion_denominator', true)}</>}
        {fields.transfer === 'FIXED' && field('amount', true)}
        {field('stage_limit')}
      </>}
    </fieldset>
    {entry === 'rates' && fields.method !== 'DIRECT' && <fieldset disabled={busy}>
      <legend>Операнды</legend>
      {operands.map((operand, index) => <div key={index} className="arm2-grid">
        <label>Вид источника<select value={operand.kind} onChange={event =>
          setOperand(index, {kind: event.target.value as Operand['kind'], id: ''})}>
          <option value="op_id">Физический показатель</option>
          {['PROPORTIONAL_STAGE', 'RESIDUAL_RC'].includes(fields.method) && <option value="rc_id">Расчётная строка</option>}
        </select></label>
        <label>Источник<select required value={operand.id} onChange={event => setOperand(index, {id: event.target.value})}>
          <option value="">Выберите источник</option>
          {dedup((operand.kind === 'op_id' ? physical.data : rates.data?.items) ?? []).map(row =>
            <option value={row.id} key={row.id}>{row.name}</option>)}
        </select></label>
        <label>Числитель<input required min="1" type="number" value={operand.numerator} onChange={event =>
          setOperand(index, {numerator: event.target.value})}/></label>
        <label>Знаменатель<input required min="1" type="number" value={operand.denominator} onChange={event =>
          setOperand(index, {denominator: event.target.value})}/></label>
        <button type="button" onClick={() => setOperands(current => current.filter((_, n) => n !== index))}>Убрать операнд</button>
      </div>)}
      <button type="button" onClick={() => setOperands(current => [...current, blankOperand])}>Добавить операнд</button>
    </fieldset>}
    <div className="arm2-actions"><button className="arm2-create" type="submit" disabled={busy}>Сохранить</button>
      <button type="button" disabled={busy} onClick={() => {clear(); guard.current = false; setEntry(undefined);}}>Отмена</button></div>
  </form>;
}

function dedup(rows: Choice[]) {
  return [...new Map(rows.map(row => [row.id, row])).values()];
}
