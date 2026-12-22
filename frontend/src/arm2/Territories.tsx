import {useState} from 'react';
import {Link, Navigate, Route, Routes, useNavigate, useParams, useSearchParams} from 'react-router-dom';
import {api} from '../api';
import {detail} from './api';
import {DeletionMark} from './Deletion';
import {CatalogHeader, ErrorMessage, Field, History, SaveForm, useAlive, useLoad} from './shared';
import {useDraftCache, useDraftGuard} from './useDraftGuard';

const base = '/arm2/territories';
type Kind = 'TERR' | 'CELL';
type Period = {valid_from: string; valid_to: string | null};
type Entry = {
  id: string; version: number; name: string; description: string | null; source_id: string | null;
  display_order: number; state: 'ACTIVE' | 'ARCHIVED'; valid_from: string; valid_to: string | null;
  as_of_state?: 'ACTIVE' | 'ARCHIVED';
  address_description?: string | null;
  territory_periods?: (Period & {territory_id: string})[];
  district_periods?: (Period & {district_id: number})[];
  wialon_periods?: (Period & {resource_id: number; zone_id: number})[];
};
type Tree = {as_of: string; items: (Entry & {cells: Entry[]})[]};
type District = {id: number; name: string; active: boolean};
const empty: Entry = {id: '', version: 0, name: '', description: null, source_id: null, display_order: 0,
  state: 'ACTIVE', valid_from: '', valid_to: null};
const activeOn = (item: Period, day: string) => item.valid_from <= day && (!item.valid_to || day < item.valid_to);
const recordPath = (id: string) => base + '/' + encodeURIComponent(id);

export default function Territories({editable, importable}: {editable: boolean; importable: boolean}) {
  return <Routes>
    <Route index element={<TerritoryTree editable={editable} importable={importable}/>}/>
    <Route path="new/:kind" element={editable ? <Card editable/> : <Navigate to={base} replace/>}/>
    <Route path=":id" element={<Card editable={editable}/>}/>
    <Route path="*" element={<Navigate to={base} replace/>}/>
  </Routes>;
}

function TerritoryTree({editable, importable}: {editable: boolean; importable: boolean}) {
  const [params, setParams] = useSearchParams();
  const day = params.get('as_of') ?? '';
  const query = params.get('q') ?? '';
  const archive = params.get('include_archive') === 'true';
  const update = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, {replace: true});
  };
  const tree = useLoad(signal => detail<Tree>(base + '?' + params.toString(), signal), [day, query, archive]);
  const [seed, setSeed] = useState<{busy: boolean; message?: string; error?: unknown}>({busy: false});
  const alive = useAlive();

  return <article>
    <CatalogHeader title="Территории">
      {importable && <button type="button" disabled={seed.busy} onClick={async () => {
        setSeed({busy: true});
        try {
          const report = await api<{created: number; territories: number; cells: number}>(base + '/seed', 'POST');
          if (alive.current) {
            setSeed({busy: false, message: report.created
              ? `Добавлено территорий: ${report.territories}. Клеток: ${report.cells}.`
              : 'Начальный набор уже загружен.'});
            tree.reload();
          }
        } catch (error) {if (alive.current) setSeed({busy: false, error});}
      }}>{seed.busy ? 'Загрузка…' : 'Загрузить начальный набор'}</button>}
      {editable && <Link className="arm2-create" to={base + '/new/TERR'}>+ Новая территория</Link>}
    </CatalogHeader>
    <div className="arm2-grid">
      <label className="arm2-field">Поиск по названию, ID или адресу
        <input value={query} onChange={event => update('q', event.target.value)}/>
      </label>
      <label className="arm2-field">На дату
        <input type="date" value={day || tree.data?.as_of || ''} onChange={event => update('as_of', event.target.value)}/>
      </label>
      <label><input type="checkbox" checked={archive} onChange={event => update('include_archive', event.target.checked ? 'true' : '')}/> Показать архив</label>
    </div>
    {seed.message && <p role="status">{seed.message}</p>}
    <ErrorMessage error={seed.error}/>
    <ErrorMessage error={tree.error} retry={tree.reload}/>
    {tree.loading && <p role="status">Загружаем территории…</p>}
    {tree.data?.items.length === 0 && <p>Территории не найдены.</p>}
    {tree.data?.items.map(area => <details key={area.id} open={query.trim() ? true : undefined}>
      <summary><strong>{area.name}</strong> · {area.id} · Клеток: {area.cells.length}</summary>
      <p><Link to={recordPath(area.id)}>Открыть территорию</Link>
        {editable && area.state === 'ACTIVE' && <> · <Link to={base + '/new/CELL?parent=' + area.id}>Добавить клетку</Link></>}
      </p>
      {area.cells.length > 0 && <table><thead><tr><th>Клетка</th><th>ID</th><th>Адрес</th><th>Состояние</th></tr></thead>
        <tbody>{area.cells.map(cell => <tr key={cell.id}>
          <td><Link to={recordPath(cell.id)}>{cell.name}</Link></td>
          <td>{cell.id}</td><td>{cell.address_description}</td><td>{(cell.as_of_state ?? cell.state) === 'ACTIVE' ? 'Действует' : 'Архив'}</td>
        </tr>)}</tbody>
      </table>}
    </details>)}
  </article>;
}

function Card({editable}: {editable: boolean}) {
  const {id, kind: routeKind} = useParams();
  const [params] = useSearchParams();
  const kind = routeKind ?? (id?.startsWith('CELL-') ? 'CELL' : 'TERR');
  const catalogue = useLoad(signal => detail<Tree>(base + '?include_archive=true', signal), []);
  const card = useLoad(signal => id ? detail<Entry>(base + '/' + kind + '/' + encodeURIComponent(id), signal)
    : Promise.resolve(empty), [id, kind]);
  const districts = useLoad(signal => kind === 'TERR' ? detail<District[]>(base + '/districts', signal)
    : Promise.resolve([]), [kind]);
  const error = card.error || catalogue.error || districts.error;
  const reload = () => {card.reload(); catalogue.reload(); districts.reload();};
  if (kind !== 'TERR' && kind !== 'CELL') return <Navigate to={base} replace/>;
  if (error || !card.data || !catalogue.data || !districts.data) return <>
    <Link to={base}>← К списку</Link>
    <ErrorMessage error={error} retry={reload}/>
    {!error && <p role="status">Загружаем карточку…</p>}
  </>;
  return <Editor key={id ?? kind} kind={kind} original={card.data} tree={catalogue.data} districts={districts.data}
    initialParent={params.get('parent') ?? ''} editable={editable} reload={reload}/>;
}

function values(entry: Entry, day: string, parent: string) {
  const membership = entry.territory_periods?.find(item => activeOn(item, day));
  const wialon = entry.wialon_periods?.find(item => activeOn(item, day));
  return {
    name: entry.name, description: entry.description ?? '', address_description: entry.address_description ?? '',
    display_order: String(entry.display_order), state: entry.state, valid_from: entry.valid_from || day,
    valid_to: entry.valid_to ?? '', territory: membership?.territory_id ?? parent,
    districts: entry.district_periods?.filter(item => activeOn(item, day)).map(item => item.district_id) ?? [],
    resource: String(wialon?.resource_id ?? ''), zone: String(wialon?.zone_id ?? ''),
  };
}

type Draft = ReturnType<typeof values>;
type Parked = {current: Entry; draft: Draft; effective: string; confirmed: boolean};

function Editor({kind, original, tree, districts, initialParent, editable, reload}: {
  kind: Kind; original: Entry; tree: Tree; districts: District[]; initialParent: string; editable: boolean; reload: () => void;
}) {
  const navigate = useNavigate();
  const alive = useAlive();
  const cache = useDraftCache<Parked>();
  const resource = base + '/' + kind + (original.id ? '/' + original.id : '');
  const [{current, draft, effective, confirmed}, setEditor] = useState<Parked>(() =>
    cache.get(resource) ?? {current: original, draft: values(original, tree.as_of, initialParent), effective: '', confirmed: false});
  const [history, setHistory] = useState(false);
  const old = values(current, effective || tree.as_of, initialParent);
  const changed = (key: keyof Draft) => JSON.stringify(draft[key]) !== JSON.stringify(old[key]);
  const membershipChanged = changed('territory');
  const districtsChanged = changed('districts');
  const wialonChanged = changed('resource') || changed('zone');
  const critical = !!current.id && (
    membershipChanged || districtsChanged || wialonChanged || changed('valid_to') || changed('state')
  );
  const baseline = values(current, tree.as_of, initialParent);
  const discard = () => cache.delete(resource);
  const guard = useDraftGuard(editable && (JSON.stringify(draft) !== JSON.stringify(baseline) || !!effective),
    () => cache.set(resource, {current, draft, effective, confirmed}), discard);
  const patch = <K extends keyof Draft,>(key: K, value: Draft[K]) =>
    setEditor(state => ({...state, draft: {...state.draft, [key]: value}}));
  const scalar = (key: 'name' | 'description' | 'address_description' | 'display_order', label: string) =>
    <Field field={key} label={label} required={key === 'name'} value={draft[key]}
      change={value => patch(key, String(value ?? ''))}/>;

  return <article>
    <Link to={base}>← К списку</Link>
    <CatalogHeader title={current.name || (kind === 'TERR' ? 'Новая территория' : 'Новая клетка')}>
      <DeletionMark kind={kind} id={current.id} version={current.version} editable={editable}/>
      {current.id && <button type="button" aria-expanded={history} onClick={() => setHistory(!history)}>История</button>}
    </CatalogHeader>
    {current.id && <p>{current.id}{current.source_id && <> · Исходный ID {current.source_id}</>}</p>}
    <SaveForm resource={resource} original={{id: current.id, version: current.version, name: current.name}}
      allowed={editable} reload={() => {discard(); guard.current = false; reload();}} submit={async () => {
        const creating = !current.id;
        const body = {
          name: draft.name, description: draft.description || null, display_order: Number(draft.display_order),
          state: draft.state, valid_from: draft.valid_from, valid_to: draft.valid_to || null,
          ...(kind === 'CELL' ? {
            address_description: draft.address_description || null,
            ...((creating || membershipChanged) ? {territory_id: draft.territory} : {}),
            ...((creating || wialonChanged) ? {wialon: draft.resource || draft.zone
              ? {resource_id: Number(draft.resource), zone_id: Number(draft.zone)} : null} : {}),
          } : (creating || districtsChanged) ? {district_ids: draft.districts} : {}),
          ...(!creating ? {expected_version: current.version, effective: effective || null, confirmed} : {}),
        };
        const saved = await api<Entry>(resource, creating ? 'POST' : 'PUT', body);
        discard();
        guard.current = false;
        if (!alive.current) return;
        if (creating) navigate(recordPath(saved.id), {replace: true});
        else setEditor({current: saved, draft: values(saved, tree.as_of, initialParent), effective: '', confirmed: false});
      }}>
      {canEdit => <fieldset disabled={!canEdit}>
        <div className="arm2-grid">
          {scalar('name', 'Название')}{scalar('description', 'Описание')}
          {kind === 'CELL' && scalar('address_description', 'Адресное описание')}
          {scalar('display_order', 'Порядок')}
          <label className="arm2-field">Начало
            <input required type="date" value={draft.valid_from} onChange={e => patch('valid_from', e.target.value)}/>
          </label>
          <label className="arm2-field">Окончание
            <input type="date" value={draft.valid_to} onChange={e => patch('valid_to', e.target.value)}/>
          </label>
          <Field field="state" label="Состояние" value={draft.state}
            options={[{value: 'ACTIVE', label: 'Действует'}, {value: 'ARCHIVED', label: 'Архив'}]}
            change={v => patch('state', v === 'ARCHIVED' ? 'ARCHIVED' : 'ACTIVE')}/>
        </div>
        <div className="arm2-grid">{kind === 'CELL' ? <>
          <Field field="territory" label="Территория" required value={draft.territory} change={v => patch('territory', String(v ?? ''))}
            options={[{value: '', label: 'Выберите территорию'}, ...tree.items.map(area => ({value: area.id, label: area.name}))]}/>
          <label className="arm2-field">Ресурс Wialon
            <input type="number" min="1" value={draft.resource} onChange={e => patch('resource', e.target.value)}/>
          </label>
          <label className="arm2-field">Зона Wialon
            <input type="number" min="1" value={draft.zone} onChange={e => patch('zone', e.target.value)}/>
          </label>
        </> : <label className="arm2-field">Микрорайоны
          <select multiple value={draft.districts.map(String)} onChange={e => patch('districts',
            Array.from(e.target.selectedOptions, option => Number(option.value)).sort((a,b) => a-b))}>
            {districts.map(row => <option key={row.id} value={row.id}>{row.name}{!row.active && ' · Архив'}</option>)}
          </select>
        </label>}</div>
        {current.id && <div className="arm2-grid">
          <label className="arm2-field">Дата изменения связей или окончания
            <input type="date" required={critical} value={effective} onChange={e => {
              const next = e.target.value;
              setEditor(state => {
                const shown = values(current, next || tree.as_of, initialParent);
                return {...state, effective: next, draft: {...state.draft,
                  territory: membershipChanged ? state.draft.territory : shown.territory,
                  districts: districtsChanged ? state.draft.districts : shown.districts,
                  resource: wialonChanged ? state.draft.resource : shown.resource,
                  zone: wialonChanged ? state.draft.zone : shown.zone,
                }};
              });
            }}/>
          </label>
          {critical && <label><input type="checkbox" required checked={confirmed}
            onChange={e => setEditor(state => ({...state, confirmed: e.target.checked}))}/> Подтверждаю изменение</label>}
        </div>}
      </fieldset>}
    </SaveForm>
    {current.id && <details>
      <summary>Периоды связей</summary>
      <table><thead><tr><th>Связь</th><th>Начало</th><th>Окончание</th></tr></thead>
        <tbody>
          {current.territory_periods?.map(item => <tr key={item.valid_from}>
            <td><Link to={recordPath(item.territory_id)}>{tree.items.find(area => area.id === item.territory_id)?.name ?? item.territory_id}</Link></td>
            <td>{item.valid_from}</td><td>{item.valid_to ?? 'Бессрочно'}</td>
          </tr>)}
          {current.district_periods?.map(item => <tr key={`${item.district_id}/${item.valid_from}`}>
            <td>{districts.find(row => row.id === item.district_id)?.name ?? item.district_id}</td>
            <td>{item.valid_from}</td><td>{item.valid_to ?? 'Бессрочно'}</td>
          </tr>)}
          {current.wialon_periods?.map(item => <tr key={item.valid_from}>
            <td>Wialon {item.resource_id} / {item.zone_id}</td><td>{item.valid_from}</td><td>{item.valid_to ?? 'Бессрочно'}</td>
          </tr>)}
        </tbody>
      </table>
    </details>}
    {history && current.id && <History type={kind} id={current.id}/>}
  </article>;
}
