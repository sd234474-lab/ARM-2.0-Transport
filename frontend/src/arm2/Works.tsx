import {useState} from 'react';
import {Link, Navigate, Route, Routes, useLocation, useNavigate, useParams, useSearchParams} from 'react-router-dom';
import {api} from '../api';
import {detail} from './api';
import {DeletionMark} from './Deletion';
import {CatalogHeader, ErrorMessage, Field, History, SaveForm, useAlive, useLoad} from './shared';
import {useDraftCache, useDraftGuard} from './useDraftGuard';

const base = '/arm2/works';
type Work = {
  id: string; version: number; name: string; short_name: string | null; description: string | null;
  parent_id: string | null; parent_name: string | null; unit_id: string | null; unit_symbol: string | null;
  metka_work_type_id: number | null; metka_name: string | null; archive_state: 'ACTIVE' | 'ARCHIVED';
};
type Choices = {
  units: {id: string; name: string; symbol: string}[];
  metka: {id: number; name: string}[];
};
const blank: Work = {id: '', version: 0, name: '', short_name: null, description: null, parent_id: null,
  parent_name: null, unit_id: null, unit_symbol: null, metka_work_type_id: null, metka_name: null, archive_state: 'ACTIVE'};
const emptyChoice = {value: '', label: 'Не назначено'};

export default function Works({editable}: {editable: boolean}) {
  return <Routes>
    <Route index element={<WorkTree editable={editable}/>}/>
    <Route path="new" element={editable ? <Card editable/> : <Navigate to={base} replace/>}/>
    <Route path=":id" element={<Card editable={editable}/>}/>
  </Routes>;
}

function WorkTree({editable}: {editable: boolean}) {
  const [params, setParams] = useSearchParams();
  const q = params.get('q') ?? '';
  const archive = params.has('archive');
  const list = useLoad(signal => detail<Work[]>(base + '?' + new URLSearchParams({
    q, include_archive: String(archive),
  }), signal), [q, archive]);
  const filter = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, {replace: true});
  };
  const rows = list.data ?? [];
  const visible = new Set(rows.map(row => row.id));
  const childGroups = new Map<string, Work[]>();
  for (const row of rows) {
    if (!row.parent_id || !visible.has(row.parent_id)) continue;
    const children = childGroups.get(row.parent_id) ?? [];
    children.push(row);
    childGroups.set(row.parent_id, children);
  }

  return <section>
    <CatalogHeader title="Виды работ">
      {editable && <Link className="arm2-create" to={base + '/new'} state={{back: params.toString()}}>+ Новый вид работы</Link>}
    </CatalogHeader>
    <div className="arm2-grid">
      <label className="arm2-field">Поиск по названию
        <input value={q} onChange={event => filter('q', event.target.value)}/>
      </label>
      <label><input type="checkbox" checked={archive} onChange={event => filter('archive', event.target.checked ? '1' : '')}/> Показать архив</label>
    </div>
    <ErrorMessage error={list.error} retry={list.reload}/>
    {list.loading && <p role="status">Загружаем виды работ…</p>}
    {list.data?.length === 0 && <p>Виды работ не найдены.</p>}
    <ul>{rows.filter(row => !row.parent_id || !visible.has(row.parent_id)).map(row =>
      <WorkNode key={row.id} row={row} groups={childGroups} back={params.toString()}/>)}</ul>
  </section>;
}

function WorkNode({row, groups, back}: {row: Work; groups: Map<string, Work[]>; back: string}) {
  const children = groups.get(row.id) ?? [];
  const link = <Link to={base + '/' + row.id} state={{back}}>{row.name}</Link>;
  const context = <>{row.unit_symbol && <> · {row.unit_symbol}</>}
    {row.archive_state === 'ARCHIVED' && <> · Архив</>}</>;
  return <li>{children.length ? <details>
    <summary>{link}{context}</summary>
    <ul>{children.map(child => <WorkNode key={child.id} row={child} groups={groups} back={back}/>)}</ul>
  </details> : <>{link}{context}</>}</li>;
}

function Card({editable}: {editable: boolean}) {
  const {id} = useParams();
  const {state} = useLocation();
  const back = typeof state?.back === 'string' && state.back ? base + '?' + state.back : base;
  const card = useLoad(signal => id ? detail<Work>(base + '/' + id, signal) : Promise.resolve(blank), [id]);
  const parents = useLoad(signal => detail<Work[]>(base, signal), []);
  const choices = useLoad(signal => detail<Choices>(base + '/choices', signal), []);
  const error = card.error || parents.error || choices.error;
  const reload = () => {card.reload(); parents.reload(); choices.reload();};
  if (!card.data || !parents.data || !choices.data || error) return <>
    <Link to={back}>← К списку</Link>
    <ErrorMessage error={error} retry={reload}/>
    {!error && <p role="status">Загружаем карточку…</p>}
  </>;
  return <Editor key={id ?? 'new'} editable={editable} row={card.data} parents={parents.data} choices={choices.data} reload={reload} back={back}/>;
}

type Editing = {original: Work; draft: Work};
function Editor({row, parents, choices, editable, reload, back}: {
  row: Work; parents: Work[]; choices: Choices; editable: boolean; reload: () => void; back: string;
}) {
  const navigate = useNavigate();
  const alive = useAlive();
  const resource = base + (row.id ? '/' + row.id : '');
  const cache = useDraftCache<Editing>();
  const [{original, draft}, setEditor] = useState<Editing>(() => cache.get(resource) ?? {original: row, draft: row});
  const [history, setHistory] = useState(false);
  const discard = () => cache.delete(resource);
  const guard = useDraftGuard(editable && original !== draft, () => cache.set(resource, {original, draft}), discard);
  const edit = <K extends keyof Work,>(key: K, value: Work[K]) =>
    setEditor(state => ({...state, draft: {...state.draft, [key]: value}}));

  function withCurrent(list: {value: string; label: string}[], identifier: string | number | null, label: string | null) {
    const result = [emptyChoice, ...list];
    if (identifier !== null && !list.some(item => item.value === String(identifier))) {
      result.push({value: String(identifier), label: label ?? 'Текущее значение недоступно'});
    }
    return result;
  }

  return <article>
    <Link to={back}>← К списку</Link>
    <CatalogHeader title={original.name || 'Новый вид работы'}>
      <DeletionMark kind="WORK" id={original.id} version={original.version} editable={editable}/>
      {original.id && <button type="button" aria-expanded={history} onClick={() => setHistory(!history)}>История</button>}
    </CatalogHeader>
    <SaveForm resource={resource} original={original} allowed={editable}
      reload={() => {discard(); guard.current = false; reload();}} submit={async () => {
        const {name, short_name, description, parent_id, unit_id, metka_work_type_id, archive_state} = draft;
        const body = {name, short_name, description, parent_id, unit_id, metka_work_type_id, archive_state};
        const saved = await api<Work>(resource, original.id ? 'PUT' : 'POST',
          original.id ? {...body, expected_version: original.version} : body);
        discard();
        guard.current = false;
        if (!alive.current) return;
        if (original.id) setEditor({original: saved, draft: saved});
        else navigate(base + '/' + saved.id, {replace: true});
      }}>
      {canEdit => <fieldset disabled={!canEdit} className="arm2-grid">
        <Field field="name" label="Название" required value={draft.name} change={value => edit('name', String(value ?? ''))}/>
        <Field field="short_name" label="Краткое название" value={draft.short_name} change={v => edit('short_name', v ? String(v) : null)}/>
        <Field field="description" label="Описание" value={draft.description} change={v => edit('description', v ? String(v) : null)}/>
        <Field field="parent_id" label="Родительский вид работы" value={draft.parent_id}
          options={withCurrent(parents.filter(p => p.id !== original.id).map(p => ({value: p.id, label: p.name})),
            original.parent_id, original.parent_name)} change={v => {
              edit('parent_id', v ? String(v) : null);
              if (v) edit('metka_work_type_id', null);
            }}/>
        <Field field="unit_id" label="Единица измерения" value={draft.unit_id}
          options={withCurrent(choices.units.map(u => ({value: u.id, label: u.name + ' · ' + u.symbol})), original.unit_id, original.unit_symbol)}
          change={v => edit('unit_id', v ? String(v) : null)}/>
        {!draft.parent_id && <Field field="metka_work_type_id" label="Вид работы в Метке" value={draft.metka_work_type_id}
          options={withCurrent(choices.metka.map(m => ({value: String(m.id), label: m.name})), original.metka_work_type_id, original.metka_name)}
          change={v => edit('metka_work_type_id', v ? Number(v) : null)}/>}
        <Field field="archive_state" label="Состояние" value={draft.archive_state}
          options={[{value: 'ACTIVE', label: 'Действует'}, {value: 'ARCHIVED', label: 'Архив'}]}
          change={v => edit('archive_state', v === 'ARCHIVED' ? 'ARCHIVED' : 'ACTIVE')}/>
      </fieldset>}
    </SaveForm>
    {history && original.id && <History type="WORK" id={original.id}/>}
  </article>;
}
