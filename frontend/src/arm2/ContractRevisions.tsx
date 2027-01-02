import {useState} from 'react';
import {api} from '../api';
import {detail} from './api';
import {CatalogHeader, ErrorMessage, useLoad} from './shared';
import {useDraftCache, useDraftGuard} from './useDraftGuard';

type Revision = {
  id: string; version: number; state: 'DRAFT' | 'APPROVED' | 'HISTORICAL';
  basis_kind: 'ORIGINAL' | 'AMENDMENT'; signed_on: string | null;
  document_date: string | null; effective_from: string | null; signed_amount: string | null;
  predecessor_id: string | null; basis_document_id: string | null; basis_document_revision_id: string | null;
};
type BasisDocument = {id: string; name: string};
type BasisRevision = {id: string; number: number; files: {id: string}[]};
type Report = {total: string; signed_amount: string | null; stage_count: number; rate_count: number; matches_signed_amount: boolean};
type Saved = {revision: Revision; contract_version: number};
type Draft = Omit<Revision, 'id' | 'version' | 'state'>;
const blank: Draft = {basis_kind: 'ORIGINAL', predecessor_id: null, document_date: null,
  signed_on: null, effective_from: null, signed_amount: null, basis_document_id: null, basis_document_revision_id: null};
const labels = {DRAFT: 'Черновик', APPROVED: 'Утверждена', HISTORICAL: 'Историческая'};
const dateText = (date: string | null) => date ? date.split('-').reverse().join('.') : '—';
const identity = (row: Revision) => (row.basis_kind === 'ORIGINAL' ? 'Основной договор' : 'Дополнительное соглашение')
  + (row.document_date ? ' от ' + dateText(row.document_date) : ' · дата не указана');

export default function ContractRevisions({currentRevision,onSelect,base, version, editable, approve, documents, changed}: {
  currentRevision?:string; onSelect?:(id:string)=>void;
  base: string; version: number; editable: boolean; approve: boolean; documents: boolean; changed: () => void;
}) {
  const [offset, setOffset] = useState(0);
  const cache = useDraftCache<{selected?: string; editing: Revision | 'new'; draft: Draft; version: number}>();
  const [parked] = useState(() => cache.get(base + '/revisions'));
  const [selected, setSelected] = useState<string | undefined>(parked?.selected||currentRevision);
  const [editing, setEditing] = useState<Revision | 'new' | undefined>(parked?.editing);
  const [draft, setDraft] = useState<Draft>(parked?.draft ?? blank);
  const [editVersion, setEditVersion] = useState(parked?.version ?? version);
  const [report, setReport] = useState<Report>();
  const [error, setError] = useState<unknown>();
  const [busy, setBusy] = useState(false);
  const [key, setKey] = useState<string>();
  const clear = () => cache.delete(base + '/revisions');
  const guard = useDraftGuard(Boolean(editing), () => {
    if (editing) cache.set(base + '/revisions', {selected, editing, draft, version: editVersion});
  }, clear);
  const revisions = useLoad(signal => detail<Revision[]>(base + '/revisions?offset=' + offset, signal), [base, offset, version]);
  const basis = useLoad(signal => editing && documents ? detail<BasisDocument[]>(base + '/documents', signal)
    : Promise.resolve([]), [base, Boolean(editing), documents]);
  const basisId = draft.basis_document_id;
  const bundles = useLoad(signal => basisId && editing && documents
    ? detail<{revisions: BasisRevision[]}>(base + '/documents/' + basisId + '/files', signal)
    : Promise.resolve({revisions: []}), [base, basisId, Boolean(editing), documents]);
  const current = revisions.data?.find(row => row.id === selected);
  const resource = base + '/revisions' + (selected ? '/' + selected : '');
  const pick = (row?: Revision) => {
    setSelected(row?.id);
    if(row)onSelect?.(row.id);
    setReport(undefined);
    setError(undefined);
    setKey(undefined);
    setEditing(undefined);
  };
  const action = async (execute: () => Promise<void>) => {
    setBusy(true);
    setError(undefined);
    try {await execute();}
    catch (error) {setError(error);}
    finally {setBusy(false);}
  };
  const edit = (row?: Revision) => {
    pick(row);
    setEditVersion(version);
    setEditing(row ?? 'new');
    if (!row) {
      setDraft(blank);
      return;
    }
    const {basis_kind, predecessor_id, document_date, signed_on, effective_from, signed_amount,
      basis_document_id, basis_document_revision_id} = row;
    setDraft({basis_kind, predecessor_id, document_date, signed_on, effective_from, signed_amount,
      basis_document_id, basis_document_revision_id});
  };
  const documentNeeded = Boolean(editing && editing !== 'new' && editing.basis_document_id);

  return <section>
    <CatalogHeader title="Редакции договора">
      {editable && <button className="arm2-create" type="button" disabled={busy || Boolean(editing)} onClick={() => edit()}>Новая редакция</button>}
    </CatalogHeader>
    <ErrorMessage error={error || revisions.error} retry={revisions.error ? revisions.reload : undefined}/>
    {revisions.loading && <p role="status">Загружаем редакции…</p>}
    {revisions.data && <div className="arm2-table arm2-catalog-table"><table>
      <thead><tr><th>Основание</th><th>Дата применимости</th><th>Подписанная сумма</th><th>Состояние</th></tr></thead>
      <tbody>{revisions.data.map(row => <tr key={row.id}>
        <td><button type="button" disabled={busy || Boolean(editing)} aria-pressed={selected === row.id}
          onClick={() => pick(row)}>{identity(row)}</button></td>
        <td>{dateText(row.effective_from)}</td><td>{row.signed_amount ?? '—'}</td><td>{labels[row.state]}</td>
      </tr>)}</tbody>
    </table></div>}
    {revisions.data?.length === 0 && <p>Редакций пока нет.</p>}
    {(offset > 0 || revisions.data?.length === 50) && <div className="arm2-actions">
      <button type="button" disabled={!offset || busy || Boolean(editing)} onClick={() => {pick(); setOffset(offset - 50);}}>Предыдущая страница</button>
      <button type="button" disabled={revisions.data?.length !== 50 || busy || Boolean(editing)}
        onClick={() => {pick(); setOffset(offset + 50);}}>Следующая страница</button>
    </div>}
    {editing && <form onSubmit={event => {
      event.preventDefault();
      if (busy) return;
      void action(async () => {
        const saved = await api<Saved>(resource, editing === 'new' ? 'POST' : 'PUT',
          {...draft, contract_version: editVersion, ...(editing === 'new' ? {} : {expected_version: editing.version})});
        guard.current = false;
        clear();
        setEditing(undefined);
        setSelected(saved.revision.id);
        onSelect?.(saved.revision.id);
        changed();
      });
    }}>
      <fieldset disabled={busy} className="arm2-grid">
        <label className="arm2-field">Основание<select value={draft.basis_kind} onChange={event => {
          const value = event.target.value as Revision['basis_kind'];
          setDraft({...draft, basis_kind: value, predecessor_id: null});
        }}><option value="ORIGINAL">Основной договор</option><option value="AMENDMENT">Дополнительное соглашение</option></select></label>
        {draft.basis_kind === 'AMENDMENT' && <label className="arm2-field">Предыдущая редакция<select required
          value={draft.predecessor_id ?? ''} onChange={event => setDraft({...draft, predecessor_id: event.target.value || null})}>
          <option value="">Выберите редакцию</option>
          {revisions.data?.filter(row => row.state !== 'DRAFT').map(row => <option key={row.id} value={row.id}>{identity(row)}</option>)}
        </select></label>}
        {(['document_date', 'signed_on', 'effective_from'] as const).map((field, index) =>
          <label className="arm2-field" key={field}>{[
            draft.basis_kind === 'AMENDMENT' ? 'Дата ДС (если указана)' : 'Дата документа', 'Дата подписания (если известна)', 'Дата применимости'][index]}
            <input type="date" value={draft[field] ?? ''} onChange={event => setDraft({...draft, [field]: event.target.value || null})}/></label>)}
        <label className="arm2-field">Подписанная сумма<input value={draft.signed_amount ?? ''} inputMode="decimal"
          onChange={event => setDraft({...draft, signed_amount: event.target.value.replace(',', '.') || null})}/></label>
        {documents && <>
          <label className="arm2-field">Документ<select value={basisId ?? ''} onChange={event =>
            setDraft({...draft, basis_document_id: event.target.value || null, basis_document_revision_id: null})}>
            <option value="">Выберите документ</option>
            {basis.data?.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
          </select></label>
          {basisId && <label className="arm2-field">Комплект оригиналов<select value={draft.basis_document_revision_id ?? ''}
            required onChange={event => setDraft({...draft, basis_document_revision_id: event.target.value || null})}>
            <option value="">Выберите комплект</option>
            {bundles.data?.revisions.filter(row => row.files.length > 0).map(row =>
              <option key={row.id} value={row.id}>Редакция документа {row.number} · файлов {row.files.length}</option>)}
          </select></label>}
        </>}
        {!documents && documentNeeded && <p>Для изменения документального основания нужен доступ к документам.</p>}
      </fieldset>
      <ErrorMessage error={basis.error || bundles.error}/>
      <div className="arm2-actions">
        <button type="submit" className="arm2-create" disabled={busy || (!documents && documentNeeded)}>Сохранить черновик</button>
        <button type="button" disabled={busy} onClick={() => {clear(); guard.current = false; setEditing(undefined);}}>Отмена</button>
      </div>
    </form>}
    {current && !editing && <div className="arm2-actions">
      {editable && current.state === 'DRAFT' && <button type="button" disabled={busy} onClick={() => edit(current)}>Изменить реквизиты</button>}
      <button type="button" disabled={busy} onClick={() => void action(async () => {
        setReport(await detail<Report>(resource + '/preview'));
      })}>Проверить расчёт</button>
      {approve && current.state === 'DRAFT' && report?.matches_signed_amount &&
        <button type="button" className="arm2-create" disabled={busy} onClick={() => void action(async () => {
          if (!window.confirm('Утвердить редакцию с проверенной суммой?')) return;
          const token = key ?? window.crypto.randomUUID();
          setKey(token);
          await api(resource + '/approve', 'POST', {key: token, expected_version: current.version, contract_version: version});
          setReport(undefined);
          changed();
        })}>Утвердить редакцию</button>}
    </div>}
    {report && report.signed_amount !== null && !report.matches_signed_amount &&
      <p role="status">Расчётная сумма отличается от подписанной. Проверьте условия редакции.</p>}
    {report && <dl className="arm2-grid">
      <div><dt>Расчётная сумма</dt><dd>{report.total}</dd></div>
      <div><dt>Подписанная сумма</dt><dd>{report.signed_amount ?? 'Не указана'}</dd></div>
      <div><dt>Этапов</dt><dd>{report.stage_count}</dd></div>
      <div><dt>Расчётных строк</dt><dd>{report.rate_count}</dd></div>
    </dl>}
  </section>;
}
