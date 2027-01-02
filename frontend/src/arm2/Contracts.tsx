import {useState} from 'react';
import {Link, Navigate, Route, Routes, useLocation, useNavigate, useParams, useSearchParams} from 'react-router-dom';
import {api} from '../api';
import {detail} from './api';
import type {RecordData} from './api';
import {CatalogRow} from './CatalogRow';
import ContractBreakdown, {sectionNames} from './ContractBreakdown';
import type {ContractSection} from './ContractBreakdown';
import ContractRevisions from './ContractRevisions';
import {DeletionMark} from './Deletion';
import Documents, {DocumentRoute} from './Documents';
import {PartyPicker} from './Selectors';
import {CatalogHeader, ErrorMessage, Field, History, Pagination, SaveForm, useAlive, useLoad} from './shared';
import {useDraftCache, useDraftGuard} from './useDraftGuard';
import type {Can} from './Workspace';

const base = '/arm2/contract';
const kinds = [{value: 'MK', label: 'Муниципальный контракт'}, {value: 'SUB', label: 'Субподряд'}];
const states = [{value: 'ACTIVE', label: 'Действующий'}, {value: 'ARCHIVED', label: 'Архивный'}];
const fields = {
  number: 'Номер договора', name: 'Название', subject: 'Предмет договора', document_date: 'Дата заключения', signed_on: 'Дата подписания',
  service_from: 'Начало работ', service_to: 'Окончание работ', term_end: 'Срок действия',
  ikz: 'ИКЗ', eis_url: 'Ссылка на ЕИС', note: 'Примечание',
};
const dateFields = new Set(['document_date', 'signed_on', 'service_from', 'service_to', 'term_end']);
type Contract = RecordData & {
  kind: 'MK' | 'SUB'; archive_state: 'ACTIVE' | 'ARCHIVED'; customer_name?: string | null;
  contractor_name?: string | null; display_name?: string; approved_price?: string | null;
};
type Page = {items: Contract[]; matched: number; limit: number; offset: number};
const start: Contract = {id: '', version: 0, name: '', kind: 'MK', archive_state: 'ACTIVE'};
const editAllowed = (can: Can) => can('arm2_contract_edit');

export default function Contracts({can}: {can: Can}) {
  return <Routes>
    <Route index element={<Directory can={can}/>}/>
    <Route path="new" element={editAllowed(can) ? <Card can={can}/> : <Navigate to={base} replace/>}/>
    <Route path=":id" element={<Card can={can}/>}/>
    <Route path=":parentId/documents/:id" element={<DocumentRoute parentType="CONTRACT" can={can}/>}/>
  </Routes>;
}

function Directory({can}: {can: Can}) {
  const [params, setParams] = useSearchParams();
  const q = params.get('q') ?? '';
  const kind = params.get('kind') ?? '';
  const archive = params.get('archive_state') ?? 'ACTIVE';
  const approval = params.get('approved') ?? '';
  const work = params.get('work_id') ?? '';
  const rawOffset = Number(params.get('offset') ?? 0);
  const offset = Number.isSafeInteger(rawOffset) && rawOffset >= 0 ? rawOffset : 0;
  const query = new URLSearchParams({q, limit: '100', offset: String(offset)});
  if (kind) query.set('kind', kind);
  if (archive) query.set('archive_state', archive);
  if (approval) query.set('approved', approval);
  const workAllowed = can('arm2_work_view');
  if (work && workAllowed) query.set('work_id', work);
  const page = useLoad(signal => detail<Page>(base + '/search?' + query, signal), [query.toString()]);
  const works = useLoad(signal => workAllowed ? detail<{id: string; name: string}[]>('/arm2/works', signal) : Promise.resolve([]), [workAllowed]);
  const set = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (key !== 'offset') next.delete('offset');
    next.set(key, value);
    setParams(next, {replace: true});
  };
  const state = {back: params.toString()};

  return <>
    <CatalogHeader title="Договоры">{editAllowed(can) && <Link className="arm2-create" to={base + '/new'} state={state}>+ Новый договор</Link>}</CatalogHeader>
    <div className="arm2-grid">
      <label className="arm2-field">Номер или название<input maxLength={150} value={q} onChange={event => set('q', event.target.value)}/></label>
      <Field field="kind" label="Тип договора" value={kind} options={[{value: '', label: 'Все типы'}, ...kinds]} change={value => set('kind', String(value ?? ''))}/>
      <Field field="archive_state" label="Состояние" value={archive} options={[{value: '', label: 'Все состояния'}, ...states]}
        change={value => set('archive_state', String(value ?? ''))}/>
      <Field field="approved" label="Утверждение" value={approval} options={[{value: '', label: 'Все договоры'},
        {value: 'true', label: 'Есть утверждённая редакция'}, {value: 'false', label: 'Только черновики'}]}
        change={value => set('approved', String(value ?? ''))}/>
      {workAllowed && <Field field="work_id" label="Вид работы" value={work}
        options={[{value: '', label: 'Все виды работ'}, ...(works.data ?? []).map(row => ({value: row.id, label: row.name}))]}
        change={value => set('work_id', String(value ?? ''))}/>}
    </div>
    <ErrorMessage error={page.error || works.error} retry={page.error ? page.reload : works.reload}/>
    {page.loading && <p role="status">Загружаем реестр…</p>}
    {page.data && <>
      <p>Найдено: {page.data.matched}</p>
      <div className="arm2-table arm2-catalog-table"><table>
        <thead><tr><th>Номер и название</th><th>Тип</th><th>Контрагент</th><th>Период работ</th><th>Сумма, ₽</th><th>Состояние</th></tr></thead>
        <tbody>{page.data.items.map(row => <CatalogRow key={row.id}>
          <td><Link to={base + '/' + row.id} state={state}>{[row.number, row.name !== row.number ? row.name : null].filter(Boolean).join(' · ')}</Link></td>
          <td>{kinds.find(item => item.value === row.kind)?.label}</td>
          <td>{(row.kind === 'MK' ? row.customer_name : row.contractor_name) ?? '—'}</td>
          <td>{[row.service_from, row.service_to].filter(Boolean).join(' — ') || '—'}</td>
          <td>{row.approved_price ?? '—'}</td>
          <td>{row.archive_state === 'ARCHIVED' ? 'Архив' : row.approved_price != null ? 'Утверждён' : 'Черновик'}</td>
        </CatalogRow>)}</tbody>
      </table></div>
      <Pagination offset={offset} count={offset + 100 < page.data.matched ? 100 : 0} change={next => set('offset', String(next))}/>
    </>}
  </>;
}

function Card({can}: {can: Can}) {
  const {id} = useParams();
  const {state} = useLocation();
  const back = typeof state?.back === 'string' && state.back ? base + '?' + state.back : base;
  const result = useLoad(signal => id ? detail<Contract>(base + '/' + id, signal) : Promise.resolve(start), [id]);
  return <>
    <Link to={back}>← К списку договоров</Link>
    <ErrorMessage error={result.error} retry={result.reload}/>
    {result.loading && <p role="status">Загружаем договор…</p>}
    {result.data && <ContractEditor key={id ?? 'new'} initial={result.data} can={can} reload={result.reload}/>}
  </>;
}

function ContractEditor({initial, can, reload}: {initial: Contract; can: Can; reload: () => void}) {
  const [view,setView]=useState({day:"",stage:"",revision:""});
  const resource = base + (initial.id ? '/' + initial.id : '');
  const navigate = useNavigate();
  const alive = useAlive();
  const location = useLocation();
  const [params, setParams] = useSearchParams();
  const [history, setHistory] = useState(false);
  const cache = useDraftCache<{original: Contract; draft: Contract}>();
  const [{original, draft}, setEditor] = useState(() => cache.get(resource) ?? {original: initial, draft: initial});
  const clear = () => cache.delete(resource);
  const guard = useDraftGuard(editAllowed(can) && original !== draft,
    () => cache.set(resource, {original, draft}), clear);
  const change = (field: string, value: string | null) => setEditor(state => {
    const next = {...state.draft, [field]: value} as Contract;
    if (field === 'kind' && value !== state.draft.kind) {
      for (const key of ['customer_cp_id', 'customer_org_id', 'contractor_cp_id', 'contractor_org_id', 'ikz', 'eis_url']) next[key] = null;
    }
    return {...state, draft: next};
  });
  const doc = !!initial.id && can('arm2_document_view');
  const documentTab = doc && params.get('tab') === 'documents';
  const revisionTab = !!initial.id && params.get('tab') === 'revisions';
  const section = Object.keys(sectionNames).find(key => key === params.get('tab')) as ContractSection | undefined;
  const chooseTab = (next: string) => setParams(next ? {tab: next} : {}, {replace: true, state: location.state});
  const party = (role: 'customer' | 'contractor', kind: 'CP' | 'ORG', editable: boolean) => {
    const key = role + '_' + kind.toLowerCase() + '_id';
    const label = role === 'customer' ? 'Заказчик' : 'Исполнитель';
    const permitted = can('arm2_' + kind.toLowerCase() + '_view');
    if (!permitted) return <p>{label} · сведения недоступны</p>;
    return <PartyPicker kind={kind} label={label} hideIdentifier disabled={!editable} selected={String(draft[key] ?? '')}
      change={id => change(key, id || null)}/>;
  };
  const locked = original.approved_price != null;
  return <article>
    <CatalogHeader title={original.display_name || 'Новый договор'}>
      <DeletionMark kind="CONTRACT" id={original.id} version={original.version} editable={editAllowed(can)}/>
      {original.id && <button type="button" aria-expanded={history} onClick={() => setHistory(!history)}>История</button>}
    </CatalogHeader>
    {locked && <p>Утверждённая сумма <strong>{original.approved_price} ₽</strong></p>}
    {initial.id && <div className="arm2-actions" aria-label="Разделы договора">
      <button type="button" aria-pressed={!documentTab && !revisionTab && !section} onClick={() => chooseTab('')}>Основное</button>
      {(Object.keys(sectionNames) as ContractSection[]).map(key =>
        <button type="button" key={key} aria-pressed={section === key} onClick={() => chooseTab(key)}>
          {key === 'links' ? initial.kind === 'MK' ? 'Субподряд' : 'Контракты' : sectionNames[key]}
        </button>)}
      <button type="button" aria-pressed={revisionTab} onClick={() => chooseTab('revisions')}>Соглашения</button>
      {doc && <button type="button" aria-pressed={documentTab} onClick={() => chooseTab('documents')}>Документы</button>}
    </div>}
    {documentTab ? <Documents parentType="CONTRACT" parentId={original.id} can={can}/> : revisionTab ?
      <ContractRevisions currentRevision={view.revision} onSelect={revision=>setView({revision,stage:'',day:''})} base={resource} version={initial.version} documents={doc}
        editable={editAllowed(can) && initial.archive_state === 'ACTIVE'} approve={can('arm2_contract_approve')}
        changed={reload}/> : section && initial.id ? <ContractBreakdown view={view} update={patch=>setView(old=>({...old,...patch}))} key={section} base={resource} section={section}
          contractVersion={initial.version} can={can} changed={reload}
          subcontract={initial.kind === 'SUB'}
          editable={editAllowed(can) && initial.archive_state === 'ACTIVE'
            && !(initial.kind === 'SUB' && section === 'quantities')}/> : <SaveForm
      resource={resource} original={original} allowed={editAllowed(can)}
      reload={() => {clear(); guard.current = false; reload();}} submit={async () => {
        const keys = [...Object.keys(fields), 'kind', 'archive_state', 'customer_cp_id', 'customer_org_id', 'contractor_cp_id', 'contractor_org_id'];
        const body = Object.fromEntries(keys.map(key => [key, draft[key] || null]));
        const saved = await api<Contract>(resource, original.id ? 'PUT' : 'POST',
          original.id ? {...body, expected_version: original.version} : body);
        clear();
        guard.current = false;
        if (!alive.current) return;
        if (original.id) setEditor({original: saved, draft: saved});
        else navigate(base + '/' + saved.id, {replace: true, state: location.state});
      }}>
      {editable => <fieldset disabled={!editable} className="arm2-grid">
        <Field field="archive_state" label="Состояние" value={draft.archive_state} options={states}
          change={value => change('archive_state', String(value))}/>
        <Field field="note" label={fields.note} value={draft.note} change={value => change('note', String(value ?? '') || null)}/>
        <fieldset disabled={locked} className="arm2-grid">
          <Field field="kind" label="Тип договора" value={draft.kind} options={kinds} change={value => change('kind', String(value))}/>
          {party('customer', draft.kind === 'MK' ? 'CP' : 'ORG', editable && !locked)}
          {party('contractor', draft.kind === 'MK' ? 'ORG' : 'CP', editable && !locked)}
          {Object.entries(fields).filter(([key]) => key !== 'note' && (draft.kind === 'MK' || !['ikz', 'eis_url'].includes(key))).map(([key, label]) =>
          dateFields.has(key) ? <label className="arm2-field" key={key}>{label}<input type="date" value={String(draft[key] ?? '')}
            onChange={event => change(key, event.target.value || null)}/></label> :
            <Field key={key} field={key} label={label} value={draft[key]} change={value => change(key, String(value ?? '') || null)}/>)}
        </fieldset>
      </fieldset>}
    </SaveForm>}
    {history && original.id && <History type="CONTRACT" id={original.id}/>}
  </article>;
}
