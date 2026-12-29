import { useState } from 'react';
import type { ReactNode } from 'react';
import { Link, Navigate, Route, Routes, useNavigate, useParams } from 'react-router-dom';
import { detail, save, unitGroups, unitsPath } from './api';
import type { MeasurementGroup, MeasurementUnit, RecordData, Scalar } from './api';
import { DeletionMark } from './Deletion';
import { CatalogRow } from './CatalogRow';
import { CatalogHeader, ErrorMessage, Field, History, SaveForm, useAlive, useLoad } from './shared';
import { useDraftCache, useDraftGuard } from './useDraftGuard';

interface FormField {
  key: string;
  label: string;
  options?: {value: string; label: string}[];
}
const name: FormField = {key: 'name', label: 'Наименование'};
const symbol: FormField = {key: 'symbol', label: 'Обозначение'};
const factor: FormField = {key: 'factor', label: 'Коэффициент к базовой единице'};
const groupName: FormField = {key: 'name', label: 'Наименование группы'};
const archiveState: FormField = {key: 'archive_state', label: 'Состояние', options: [
  {value: 'ACTIVE', label: 'Действует'}, {value: 'ARCHIVED', label: 'В архиве'},
]};
const empty: RecordData = {id: '', version: 0, name: ''};
const baseFields: FormField[] = [
  {key: 'base_name', label: 'Наименование базовой единицы'},
  {key: 'base_symbol', label: 'Обозначение базовой единицы'},
];

export default function Units({editable}: {editable: boolean}) {
  return <Routes>
    <Route index element={<Directory editable={editable}/>}/>
    <Route path="new" element={editable ? <GroupCard editable/> : <Navigate to={unitsPath} replace/>}/>
    <Route path=":id/new" element={editable ? <UnitCard creating editable/> : <Navigate to={unitsPath} replace/>}/>
    <Route path=":id" element={<Card editable={editable}/>}/>
    <Route path="*" element={<Navigate to={unitsPath} replace/>}/>
  </Routes>;
}

function Directory({editable}: {editable: boolean}) {
  const [includeArchive, setIncludeArchive] = useState(false);
  const result = useLoad(signal => detail<MeasurementGroup[]>(unitGroups + (includeArchive ? '?include_archive=true' : ''), signal), [includeArchive]);
  return <>
    <CatalogHeader title="Единицы измерения">
      {editable && <Link className="arm2-create" to={unitsPath + '/new'}>+ Новая группа</Link>}
    </CatalogHeader>
    <label><input type="checkbox" checked={includeArchive} onChange={event => setIncludeArchive(event.target.checked)}/> Показать архив</label>
    <ErrorMessage error={result.error} retry={result.reload}/>
    {result.loading && <p role="status">Загружаем справочник…</p>}
    {result.data?.length === 0 && <p>Групп пока нет.</p>}
    {result.data?.map(group => <details className="arm2-unit-group" key={group.id} open>
      <summary><strong>{group.name}</strong>{group.archive_state === 'ARCHIVED' && ' · Архив'}</summary>
      <div className="arm2-actions">
        <Link to={unitsPath + '/' + group.id}>Открыть группу</Link>
        {editable && group.archive_state !== 'ARCHIVED' && <Link to={unitsPath + '/' + group.id + '/new'}>Добавить единицу</Link>}
      </div>
      <div className="arm2-table arm2-catalog-table">
        <table aria-label={group.name}>
          <thead><tr><th>Наименование</th><th>Обозначение</th><th>Коэффициент</th><th>Роль</th></tr></thead>
          <tbody>{group.units.map(unit => <CatalogRow key={unit.id}>
            <td><Link to={unitsPath + '/' + unit.id}>{unit.name}</Link>{unit.archive_state === 'ARCHIVED' && ' · Архив'}</td>
            <td>{unit.symbol}</td><td>{unit.factor}</td><td>{unit.is_base && <strong>Базовая</strong>}</td>
          </CatalogRow>)}</tbody>
        </table>
      </div>
    </details>)}
  </>;
}

function Card({editable}: {editable: boolean}) {
  const {id = ''} = useParams();
  return id.startsWith('UNIT-GRP-') ? <GroupCard key={id} id={id} editable={editable}/>
    : <UnitCard key={id} editable={editable}/>;
}

function GroupCard({id, editable}: {id?: string; editable: boolean}) {
  if (!id) {
    return <Editor key="group-new" kind="UNIT-GRP" title="Новая группа" editable={editable}
      resource={unitGroups} fields={[groupName, ...baseFields]} original={empty}
      information={<p>Коэффициент базовой единицы: 1</p>}
      persist={values => save(unitGroups, values, false)}/>;
  }
  return <ExistingGroup id={id} editable={editable}/>;
}

function ExistingGroup({id, editable}: {id: string; editable: boolean}) {
  const resource = unitGroups + '/' + id;
  const result = useLoad(signal => detail<MeasurementGroup>(resource, signal), [resource]);
  const group = result.data;
  if (!group) return <Loading status={result}/>;
  const {units, ...record} = group;
  const base = units.find(unit => unit.id === group.base_unit_id);
  return <Editor key={resource} kind="UNIT-GRP" title={group.name} editable={editable} resource={resource}
    fields={record.archive_state ? [groupName, archiveState] : [groupName]} original={record} reload={result.reload}
    information={base && <p>Базовая единица: <Link to={unitsPath + '/' + base.id}>{base.name} · {base.symbol}</Link> · 1</p>}
    persist={(values, version, current) => {
      const {archive_state, ...fields} = values;
      return save(resource, {...fields, expected_version: version,
        ...(archive_state !== current.archive_state ? {archive_state} : {})}, true);
    }}/>;
}

function UnitCard({editable, creating = false}: {editable: boolean; creating?: boolean}) {
  const {id = ''} = useParams();
  return creating ? <NewUnit key={id} groupId={id} editable={editable}/>
    : <ExistingUnit key={id} id={id} editable={editable}/>;
}

function NewUnit({groupId, editable}: {groupId: string; editable: boolean}) {
  const group = useLoad(signal => detail<MeasurementGroup>(unitGroups + '/' + groupId, signal), [groupId]);
  if (!group.data) return <Loading status={group}/>;
  const resource = unitGroups + '/' + groupId + '/units';
  return <Editor kind="UNIT" title="Новая единица" editable={editable} resource={resource}
    fields={[name, symbol, factor]} original={empty}
    information={<Link to={unitsPath + '/' + groupId}>{group.data.name}</Link>}
    persist={values => save(resource, values, false)}/>;
}

function ExistingUnit({id, editable}: {id: string; editable: boolean}) {
  const resource = unitsPath + '/' + id;
  const result = useLoad(signal => detail<MeasurementUnit>(resource, signal), [resource]);
  const unit = result.data;
  if (!unit) return <Loading status={result}/>;
  return <Editor kind="UNIT" title={unit.name} editable={editable} resource={resource}
    fields={unit.is_base ? [name, symbol] : [name, symbol, factor, ...(unit.archive_state ? [archiveState] : [])]}
    original={unit} reload={result.reload} information={<>
      <p>Группа: <Link to={unitsPath + '/' + unit.group_id}>{unit.group_name}</Link></p>
      {unit.is_base && <p>Базовая единица · коэффициент 1</p>}
    </>}
    persist={(values, version, current) => {
      const {factor: coefficient, archive_state, ...fields} = values;
      const body: Record<string, Scalar> = {...fields, expected_version: version};
      if (coefficient !== undefined && coefficient !== current.factor) body.factor = coefficient;
      if (archive_state !== undefined && archive_state !== current.archive_state) body.archive_state = archive_state;
      return save(resource, body, true);
    }}/>;
}

function Loading({status}: {status: {error: unknown; loading: boolean; reload: () => void}}) {
  return <><Link to={unitsPath}>← К списку</Link>
    <ErrorMessage error={status.error} retry={status.reload}/>
    {status.loading && <p role="status">Загружаем карточку…</p>}
  </>;
}

type EditorState = {current: RecordData; draft: Record<string, string>};
interface EditorProps {
  kind: 'UNIT' | 'UNIT-GRP';
  title: string;
  editable: boolean;
  resource: string;
  fields: FormField[];
  original: RecordData;
  information?: ReactNode;
  reload?: () => void;
  persist: (draft: Record<string, string>, version: number, current: RecordData) => Promise<RecordData>;
}

function Editor({kind, title, editable, resource, fields, original, information, reload, persist}: EditorProps) {
  const navigate = useNavigate();
  const alive = useAlive();
  const parked = useDraftCache<EditorState>();
  const values = (row: RecordData) => Object.fromEntries(fields.map(({key}) => [key, String(row[key] ?? '')]));
  const [{current, draft}, setEditor] = useState<EditorState>(() =>
    parked.get(resource) ?? {current: original, draft: values(original)});
  const [history, setHistory] = useState(false);
  const discard = () => {parked.delete(resource);};
  const dirty = fields.some(({key}) => draft[key] !== String(current[key] ?? ''));
  const guard = useDraftGuard(editable && dirty, () => parked.set(resource, {current, draft}), discard);

  return <article>
    <Link to={unitsPath}>← К списку</Link>
    <CatalogHeader title={current.name || title}>
      <DeletionMark kind={kind} id={current.id} version={current.version} editable={editable}/>
      {current.id && <button type="button" aria-expanded={history} onClick={() => setHistory(open => !open)}>История</button>}
    </CatalogHeader>
    {information}
    <SaveForm resource={resource} original={current} allowed={editable}
      reload={() => {discard(); guard.current = false; reload?.();}}
      submit={async () => {
        const saved = await persist(draft, current.version, current);
        discard();
        guard.current = false;
        if (!alive.current) return;
        if (!current.id) {
          navigate(unitsPath + '/' + saved.id, {replace: true});
          return;
        }
        const updated = {...current, ...saved};
        setEditor({current: updated, draft: values(updated)});
      }}>
      {canEdit => <fieldset disabled={!canEdit} className="arm2-grid">{fields.map(({key, label, options}) =>
        <Field key={key} field={key} label={label} required value={draft[key]} options={options}
          change={value => setEditor({current, draft: {...draft, [key]: String(value ?? '')}})}/>)}</fieldset>}
    </SaveForm>
    {history && current.id && <History type={kind} id={current.id}/>}
  </article>;
}
