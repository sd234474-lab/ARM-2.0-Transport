import {Fragment, useEffect, useRef, useState} from 'react';
import {Link, useNavigate, useParams} from 'react-router-dom';
import {api, ApiError} from '../api';
import {apiUrl} from '../workspace';
import {pageSize} from './api';
import type {CurrentObject, DocumentFile} from './api';
import type {CalibrationState} from './Calibration';
import {openFilePreview} from './filePreviewWindow';
import {CustomerApprovalFilter, plateLabel, VehicleFilterFields, vehicleFilterKeys} from './SearchCatalog';
import {approvalDecisionLabel} from './model';
import {CatalogHeader, ErrorMessage, History, Pagination, ReferenceLabel, useAlive, useLoad} from './shared';
import {useDraftCache, useDraftGuard} from './useDraftGuard';
import type {Can} from './Workspace';

interface Correspondence {number: string; date: string}
interface Decision {id: string; vehicle_id: string; vehicle_name?: string | null; plate_number: string; volume_m3: number; state: string; version: number; response_file_id: string | null; decided_at: string | null; decided_by: number | null}
interface Approval {id: string; version: number; contract_number_1: string; contract_number_2: string; created_at: string; author_id: number; letter_file_id: string; package_file_id: string; response_file_ids: string[]; letter_reference?: Partial<Correspondence>; response_references?: Record<string, Correspondence>; files: DocumentFile[]; decisions: Decision[]}
import { DeletionMark } from './Deletion';

const endpoint = '/arm2/approvals';
const letterLimit = 100;
const referenceLabel = (ref?: Partial<Correspondence>) =>
  [ref?.number && `№ ${ref.number}`, ref?.date?.split('-').reverse().join('.')].filter(Boolean).join(' от ') || 'Реквизиты не указаны';
const decisionReference = (row: Approval, decision: Decision) =>
  decision.response_file_id ? referenceLabel(row.response_references?.[decision.response_file_id]) : '—';
const vehicleLabel = (decision: Decision) => decision.vehicle_name || plateLabel(decision.plate_number);

export default function Approvals({editable}: {editable: boolean}) {
  const [offset, setOffset] = useState(0);
  const [expanded, setExpanded] = useState<string>();
  const result = useLoad(signal => api<Approval[]>(endpoint + '?offset=' + offset, 'GET', undefined, signal), [offset]);
  return <section>
    <CatalogHeader title="Согласование с заказчиком">{editable && <Link className="arm2-create" to="/arm2/approvals/new">Новое письмо</Link>}</CatalogHeader>
    <ErrorMessage error={result.error} retry={result.reload}/>
    {result.loading && <p role="status">Загружаем письма…</p>}
    {result.data && (result.data.length || offset ? <>
      <div className="arm2-table arm2-catalog-table arm2-approval-journal"><table>
        <thead><tr><th>Исходящее письмо</th><th>Контракты</th><th>Ответы заказчика</th><th>Согласовано</th><th>Техника</th></tr></thead>
        <tbody>{result.data.map(row => <Fragment key={row.id}>
          <tr>
            <td><Link to={`${endpoint}/${row.id}`}>{referenceLabel(row.letter_reference)}</Link><small>{row.id}</small></td>
            <td>{row.contract_number_1} / {row.contract_number_2}</td>
            <td>{row.response_file_ids.length ? <ul>{row.response_file_ids.map(id =>
              <li key={id}>{referenceLabel(row.response_references?.[id])}</li>)}</ul> : 'Ответов пока нет'}</td>
            <td>{row.decisions.filter(decision => decision.state === 'APPROVED').length} из {row.decisions.length}</td>
            <td><button type="button" aria-expanded={expanded === row.id}
              onClick={() => setExpanded(current => current === row.id ? undefined : row.id)}>
              {expanded === row.id ? 'Свернуть' : 'Показать машины'}
            </button></td>
          </tr>
          {expanded === row.id && <tr><td colSpan={5}>
            <table aria-label="Решения по машинам"><thead><tr><th>Машина</th><th>Госномер</th><th>Объём, м³</th><th>Решение</th><th>Ответ заказчика</th></tr></thead>
              <tbody>{row.decisions.map(decision => <tr key={decision.id}>
                <td><Link to={`/arm2/veh/${decision.vehicle_id}`}>{vehicleLabel(decision)}</Link></td>
                <td>{plateLabel(decision.plate_number)}</td><td>{decision.volume_m3}</td>
                <td>{approvalDecisionLabel(decision.state)}</td><td>{decisionReference(row, decision)}</td>
              </tr>)}</tbody>
            </table>
          </td></tr>}
        </Fragment>)}</tbody>
      </table></div>
      <Pagination offset={offset} count={result.data.length} change={next => {setOffset(next); setExpanded(undefined);}}/>
    </> : <p>Заявок пока нет</p>)}
  </section>;
}

interface LetterLayout {
  sender: string; recipient: string; number: string; date: string;
  subject: string; body: string; signature: string;
}
interface LetterDraft {first: string; second: string; selection: CalibrationState[]; key: string; layout?: LetterLayout}
interface Candidate extends CalibrationState {type_name: string | null; document: {id: string; label: string} | null}

export function NewApproval({can}: {can: Can}) {
  const cache = useDraftCache<LetterDraft>();
  useEffect(() => {cache.delete("approval:letter");}, [cache]);
  const [draft, setDraft] = useState<LetterDraft>(() => cache.get("approval:letter") ?? {first: '', second: '', selection: [], key: crypto.randomUUID()});
  const [defaultLayout] = useState<LetterLayout>(() => ({
    sender: '', recipient: '', number: '', date: new Intl.DateTimeFormat('sv-SE').format(new Date()),
    subject: 'О согласовании техники',
    body: 'Просим согласовать технику по указанным контрактам. Объёмы кузовов приведены по справкам о тарировке.',
    signature: '',
  }));
  const layout = draft.layout ?? defaultLayout;
  const [offset, setOffset] = useState(0), [busy, setBusy] = useState(false), [error, setError] = useState<unknown>();
  const [filters, setFilters] = useState<Record<string, string>>({state: 'Действующая'});
  const [completed, setCompleted] = useState<{request_id: string; current_object: CurrentObject}>();
  const inFlight = useRef(false), alive = useAlive(), navigate = useNavigate();
  const dirty = !!draft.first || !!draft.second || !!draft.selection.length || !!draft.layout || busy;
  const guard = useDraftGuard(dirty, () => {cache.set("approval:letter", draft);}, () => {cache.delete("approval:letter");});
  const params = new URLSearchParams({offset: String(offset)});
  for (const key of vehicleFilterKeys) {
    const value = filters[key];
    if (value && value !== 'ALL') params.set(key, value);
  }
  const query = params.toString();
  const result = useLoad(signal => api<{items: Candidate[]; matched: number}>(endpoint + '/candidates/search?' + query, 'GET', undefined, signal), [query]);
  const rows = result.data?.items ?? [];
  const ids = new Set(draft.selection.map(row => row.vehicle_id));
  const eligible = rows.filter(row => row.letter_eligible);
  const available = eligible.filter(row => !ids.has(row.vehicle_id));
  const allSelected = eligible.length > 0 && available.length === 0;
  const selectedOutsidePage = ids.size - rows.filter(row => ids.has(row.vehicle_id)).length;
  const remaining = letterLimit - ids.size;
  const change = (next: Partial<LetterDraft>) => {setDraft({...draft, ...next, key: crypto.randomUUID()}); setError(undefined);};
  const editLetter = (field: keyof LetterLayout, value: string) => change({layout: {...layout, [field]: value}});
  const filter = (values: Record<string, string>) => {setFilters(previous => ({...previous, ...values})); setOffset(0);};
  const selectPage = () => {
    if (allSelected) {
      const visible = new Set(eligible.map(row => row.vehicle_id));
      change({selection: draft.selection.filter(row => !visible.has(row.vehicle_id))});
    } else if (available.length <= remaining) {
      change({selection: [...draft.selection, ...available]});
    }
  };
  const canIssue = !!(draft.first.trim() && draft.second.trim() && draft.selection.length && layout.subject.trim());
  const submit = async () => {
    if (inFlight.current || !canIssue) return;
    inFlight.current = true; setBusy(true); setError(undefined);
    try {
      const value = await api<{request_id: string; current_object?: CurrentObject}>(endpoint + '/letter', 'POST', {command_id: draft.key,
        contract_number_1: draft.first, contract_number_2: draft.second,
        layout: {...layout, date: layout.date || null},
        vehicles: draft.selection.map(row => ({vehicle_id: row.vehicle_id, vehicle_version: row.vehicle_version}))});
      if (alive.current) {
        guard.current = false;
        cache.delete("approval:letter");
        if (value.current_object) setCompleted({request_id: value.request_id, current_object: value.current_object});
        else navigate('/arm2/approvals/' + value.request_id);
      }
    } catch (error) {if (alive.current) setError(error);}
    finally {inFlight.current = false; if (alive.current) setBusy(false);}
  };
  if (completed) return <section><Link to="/arm2/approvals">← К заявкам</Link><h2>Результат выпуска письма</h2>
    <ReferenceLabel label={completed.request_id} current={completed.current_object}/></section>;
  return <section><Link to="/arm2/approvals">← К заявкам</Link><h2>Одно письмо по двум контрактам</h2><ErrorMessage error={error}/><ErrorMessage error={result.error} retry={result.reload}/><fieldset disabled={busy}>
    <div className="arm2-grid"><label>Первый номер контракта *<input maxLength={160} value={draft.first} onChange={e => change({first: e.target.value})}/></label><label>Второй номер контракта *<input maxLength={160} value={draft.second} onChange={e => change({second: e.target.value})}/></label></div>
    <p>Оба номера войдут в шапку одного письма. Решение заказчика принимается один раз по каждой машине и её характеристикам.</p>
    <div className="arm2-grid arm2-filters">
      <VehicleFilterFields can={can} get={key => filters[key] || ''} change={filter}>
        <label className="arm2-field">Wialon<select value={filters.wialon || ''} onChange={e => filter({wialon: e.target.value})}>
          <option value="">Любой</option><option value="present">С Wialon ID</option><option value="missing">Без Wialon ID</option>
        </select></label>
        <CustomerApprovalFilter get={key => filters[key] || ''} change={filter}/>
      </VehicleFilterFields>
    </div>
    {result.loading && <p role="status">Загружаем технику…</p>}
    {result.data && <>
      <p className="arm2-counts">Найдено: {result.data.matched}</p>
      {rows.length ? <div className="arm2-table arm2-catalog-table arm2-approval-candidates"><table>
        <thead><tr>
          <th scope="col"><label className="checkbox">
            <input type="checkbox" checked={allSelected}
              ref={input => {if (input) input.indeterminate = !allSelected && available.length < eligible.length;}}
              disabled={!eligible.length || (!allSelected && available.length > remaining)} onChange={selectPage}/>
            Выбрать все на странице
          </label></th>
          <th scope="col">Имя техники</th><th scope="col">Госномер</th><th scope="col">Документ</th>
          <th scope="col">Объём, м³</th><th scope="col">Решение заказчика</th><th scope="col">К письму</th>
        </tr></thead>
        <tbody>{rows.map(row => {
          const path = '/arm2/veh/' + encodeURIComponent(row.vehicle_id);
          const selected = ids.has(row.vehicle_id);
          const state = approvalDecisionLabel(row.customer.state);
          return <tr key={row.vehicle_id}>
            <td><input type="checkbox" aria-label={`Выбрать ${row.name}, ${plateLabel(row.plate_number)}`}
              checked={selected} disabled={!selected && (!row.letter_eligible || remaining === 0)}
              onChange={e => change({selection: e.target.checked ? [...draft.selection, row] :
                draft.selection.filter(item => item.vehicle_id !== row.vehicle_id)})}/></td>
            <td><Link to={path} target="_blank" rel="noopener noreferrer">{row.name}</Link>
              {row.type_name && <small>{row.type_name}</small>}</td>
            <td className="arm2-approval-nowrap">{plateLabel(row.plate_number)}</td>
            <td>{row.document ? <Link to={`${path}/documents/${encodeURIComponent(row.document.id)}`}
              target="_blank" rel="noopener noreferrer">{row.document.label}</Link> : '—'}</td>
            <td>{row.volume_m3?.toLocaleString('ru-RU') ?? '—'}</td>
            <td>{row.customer.request_id ? <Link to={`/arm2/approvals/${encodeURIComponent(row.customer.request_id)}`}
              target="_blank" rel="noopener noreferrer">{state}</Link> : state}</td>
            <td>{row.letter_eligible ? 'Готова' : <>Недоступна<small>{row.reasons.join('. ')}</small></>}</td>
          </tr>;
        })}</tbody>
      </table></div> : <p>По заданным условиям техники нет</p>}
      {offset + pageSize < result.data.matched || offset > 0 ?
        <Pagination offset={offset} count={rows.length} hasNext={offset + pageSize < result.data.matched} change={setOffset}/> : null}
      {!allSelected && available.length > remaining && <p>Для выбора всей страницы не хватает мест в письме. Выберите машины по отдельности.</p>}
    </>}
    <p role="status">Выбрано: {ids.size} из {letterLimit}{selectedOutsidePage > 0 && ` · вне текущей страницы: ${selectedOutsidePage}`}</p>
    <details className="arm2-approval-letter">
      <summary>Шапка и текст письма</summary>
      <div className="arm2-grid">
        <label className="arm2-field">Номер письма
          <input maxLength={100} value={layout.number} onChange={e => editLetter('number', e.target.value)}/>
        </label>
        <label className="arm2-field">Дата письма
          <input type="date" value={layout.date} onChange={e => editLetter('date', e.target.value)}/>
        </label>
      </div>
      <div className="arm2-grid">
        <label className="arm2-field">Шапка отправителя
          <textarea rows={3} maxLength={1200} value={layout.sender} onChange={e => editLetter('sender', e.target.value)}/>
        </label>
        <label className="arm2-field">Адресат
          <textarea rows={3} maxLength={600} value={layout.recipient} onChange={e => editLetter('recipient', e.target.value)}/>
        </label>
      </div>
      <label className="arm2-field">Тема письма
        <input required maxLength={200} value={layout.subject} onChange={e => editLetter('subject', e.target.value)}/>
      </label>
      <label className="arm2-field">Текст письма
        <textarea rows={4} maxLength={4000} value={layout.body} onChange={e => editLetter('body', e.target.value)}/>
      </label>
      <label className="arm2-field">Подписант
        <textarea rows={2} maxLength={400} value={layout.signature} onChange={e => editLetter('signature', e.target.value)}/>
      </label>
    </details>
    <div className="arm2-actions">
      <button className="arm2-primary" type="button" disabled={!canIssue}
        onClick={() => void submit()}>{busy ? 'Выпускаем письмо и комплект…' : error ? 'Повторить ту же команду' : 'Выпустить PDF и ZIP'}</button>
      <button type="button" disabled={!draft.selection.length} onClick={() => change({selection: []})}>Очистить выбор</button>
    </div>
  </fieldset></section>;
}

interface SavedReferenceDraft {fileId?: string; reference: Correspondence}
interface ReplyDraft {
  file?: File; stageId: string; key: string; choices: Record<string, string>;
  reference?: Correspondence; registration?: SavedReferenceDraft;
}
const emptyReference = {number: '', date: ''};
const completeReference = (value: Correspondence) => !!value.number.trim() && !!value.date;

function CorrespondenceFields({value, change, incoming, existing}: {
  value: Correspondence; change: (value: Correspondence) => void; incoming?: boolean; existing?: Partial<Correspondence>;
}) {
  return <>
    <label className="arm2-field">{incoming ? 'Номер ответа' : 'Исходящий номер'}
      <input required maxLength={100} readOnly={!!existing?.number} value={value.number}
        onChange={event => change({...value, number: event.target.value})}/>
    </label>
    <label className="arm2-field">{incoming ? 'Дата ответа' : 'Дата исходящего письма'}
      <input required type="date" readOnly={!!existing?.date} value={value.date}
        onChange={event => change({...value, date: event.target.value})}/>
    </label>
  </>;
}
export function ApprovalRoute({editable}: {editable: boolean}) {
  const {id = ''} = useParams();
  const result = useLoad(signal => api<Approval>(endpoint + '/' + id, 'GET', undefined, signal), [id]);
  return <><Link to="/arm2/approvals">← К заявкам</Link><ErrorMessage error={result.error} retry={result.reload}/>{result.data && <ApprovalCard key={id + ':' + result.data.version} row={result.data} editable={editable} reload={result.reload}/>}</>;
}
function ApprovalCard({row, editable, reload}: {row: Approval; editable: boolean; reload: () => void}) {
  const path = endpoint + '/' + row.id;
  const replies = useDraftCache<ReplyDraft>();
  useEffect(() => {replies.delete("approval:reply:" + row.id);}, [replies, row.id]);
  const [draft, setDraft] = useState<ReplyDraft>(() => replies.get("approval:reply:" + row.id) ?? {stageId: crypto.randomUUID(), key: crypto.randomUUID(), choices: {}});
  const [busy, setBusy] = useState(false), [error, setError] = useState<unknown>(), [history, setHistory] = useState(false);
  const inFlight = useRef(false), alive = useAlive();
  const guard = useDraftGuard(!!draft.file || !!Object.keys(draft.choices).length || !!draft.reference || !!draft.registration || busy,
    () => replies.set("approval:reply:" + row.id, draft), () => replies.delete("approval:reply:" + row.id));
  const replyReference = draft.reference ?? emptyReference;
  const replyReady = !!draft.file && completeReference(replyReference) && !!Object.keys(draft.choices).length;
  const change = (values: Partial<ReplyDraft>) => {
    setDraft(current => ({...current, ...values, key: crypto.randomUUID()}));
    setError(undefined);
  };
  const register = async () => {
    const registration = draft.registration;
    if (inFlight.current || !editable || !registration || !completeReference(registration.reference)) return;
    inFlight.current = true; setBusy(true); setError(undefined);
    try {
      await api(path + '/correspondence', 'PATCH', {
        command_id: draft.key, expected_version: row.version, reference: registration.reference,
        response_file_id: registration.fileId,
      });
      if (alive.current) {
        guard.current = false;
        replies.set("approval:reply:" + row.id, {...draft, registration: undefined, key: crypto.randomUUID()});
        reload();
      }
    } catch (error) {if (alive.current) setError(error);}
    finally {inFlight.current = false; if (alive.current) setBusy(false);}
  };
  const previewReply = async () => {
    if (!draft.file || inFlight.current) return;
    if (draft.file.size > 2 * 1024 * 1024) {setError(new ApiError(413, 'Ответ должен быть не больше 2 МиБ')); return;}
    inFlight.current = true; setBusy(true); setError(undefined);
    let preview: ReturnType<typeof openFilePreview> | undefined;
    try {
      preview = openFilePreview();
      const staged = await api<{stored_name: string}>(path + '/response-stages/' + draft.stageId + '?name=' + encodeURIComponent(draft.file.name), 'PUT', draft.file);
      preview.navigate(path + '/response-stages/' + draft.stageId + '/preview', staged.stored_name);
    } catch (error) {preview?.close(); if (alive.current) setError(error);}
    finally {inFlight.current = false; if (alive.current) setBusy(false);}
  };
  const submit = async () => {
    if (inFlight.current || !editable || !draft.file || !replyReady) return;
    if (draft.file.size > 2 * 1024 * 1024) {setError(new ApiError(413, 'Ответ должен быть не больше 2 МиБ')); return;}
    inFlight.current = true; setBusy(true); setError(undefined);
    try {
      await api(path + '/response-stages/' + draft.stageId + '?name=' + encodeURIComponent(draft.file.name), 'PUT', draft.file);
      await api(path + '/response', 'POST', {command_id: draft.key, expected_version: row.version, stage_id: draft.stageId,
        reference: replyReference,
        decisions: row.decisions.filter(d => draft.choices[d.vehicle_id]).map(d => ({vehicle_id: d.vehicle_id, expected_version: d.version, state: draft.choices[d.vehicle_id]}))});
      if (alive.current) {guard.current = false; replies.delete("approval:reply:" + row.id); setDraft({stageId: crypto.randomUUID(), key: crypto.randomUUID(), choices: {}}); reload();}
    } catch (error) {if (alive.current) setError(error);}
    finally {inFlight.current = false; if (alive.current) setBusy(false);}
  };
  const file = (id: string, label: string, preview = true) => {
    const original = row.files.find(candidate => candidate.id === id);
    if (!original) return null;
    const url = `${path}/files/${id}`;
    const download = `${url}/download${id === row.package_file_id ? '?for_dispatch=true' : ''}`;
    return <span className="arm2-actions" key={id}>
      {preview && <button type="button" onClick={() => openFilePreview(url + '/preview', original.download_name || original.stored_name)}>{label}</button>}
      <a href={apiUrl(download)} download>{preview ? 'Скачать оригинал' : label}</a>
    </span>;
  };
  const editReference = (fileId?: string) => {
    const existing = fileId ? row.response_references?.[fileId] : row.letter_reference;
    change({registration: {fileId, reference: {...emptyReference, ...existing}}});
  };
  const registration = draft.registration;
  const editor = registration && <fieldset className="arm2-approval-letter" disabled={busy || !editable}>
    <legend>{registration.fileId ? 'Реквизиты сохранённого ответа' : 'Реквизиты исходящего письма'}</legend>
    <div className="arm2-grid">
      <CorrespondenceFields incoming={!!registration.fileId} value={registration.reference}
        existing={registration.fileId ? undefined : row.letter_reference}
        change={reference => change({registration: {...registration, reference}})}/>
    </div>
    <button className="arm2-primary" type="button" disabled={!completeReference(registration.reference)}
      onClick={() => void register()}>Сохранить реквизиты</button>
    <button type="button" onClick={() => change({registration: undefined})}>Отмена</button>
  </fieldset>;
  return <section><header className="arm2-actions"><h2>Исходящее письмо · {referenceLabel(row.letter_reference)}</h2><DeletionMark kind="APPROVAL" id={row.id} version={row.version} editable={editable}/></header>
    <p>{row.id} · Контракты {row.contract_number_1} / {row.contract_number_2} · Сформировано {new Date(row.created_at).toLocaleString('ru-RU')} · Версия {row.version}</p>
    <div className="arm2-actions">{file(row.letter_file_id, 'Открыть письмо')}{file(row.package_file_id, 'Скачать ZIP со справками', false)}</div>
    {editable && (!row.letter_reference?.number || !row.letter_reference?.date) &&
      <button type="button" disabled={busy} onClick={() => editReference()}>Указать реквизиты исходящего письма</button>}
    {registration && !registration.fileId && editor}
    <ErrorMessage error={error}/>
    <fieldset disabled={!editable || busy}>
      <div className="arm2-table arm2-catalog-table arm2-approval-journal"><table>
        <thead><tr><th>Машина / госномер</th><th>Объём, м³</th><th>Текущее решение</th><th>Ответ заказчика</th><th>Принять из ответа</th></tr></thead>
        <tbody>{row.decisions.map(d => <tr key={d.id} id={d.id}>
          <td><Link to={'/arm2/veh/' + d.vehicle_id}>{vehicleLabel(d)}</Link><small>{plateLabel(d.plate_number)}</small></td>
          <td>{d.volume_m3}</td><td>{approvalDecisionLabel(d.state)}</td><td>{decisionReference(row, d)}</td>
          <td><div className="arm2-approval-row-actions">
            <select aria-label={'Решение ' + d.plate_number} value={draft.choices[d.vehicle_id] ?? ''} onChange={e => {
              const choices = {...draft.choices};
              if (e.target.value) choices[d.vehicle_id] = e.target.value;
              else delete choices[d.vehicle_id];
              change({choices});
            }}><option value="">Не изменять</option><option value="APPROVED">Согласовано</option><option value="REJECTED">Отклонено</option></select>
            <DeletionMark kind="APPROVAL-ITEM" id={d.id} version={d.version} editable={editable}/>
          </div></td>
        </tr>)}</tbody>
      </table></div>
      <div className="arm2-grid arm2-approval-response-fields">
        <label className="arm2-field">Ответ заказчика (PDF/JPG/PNG, до 2 МиБ)
          <input type="file" accept=".pdf,.jpg,.jpeg,.png" onChange={e => change({file: e.target.files?.[0], stageId: crypto.randomUUID()})}/>
        </label>
        <CorrespondenceFields incoming value={replyReference} change={reference => change({reference})}/>
      </div>
      {draft.file && <p>{draft.file.name}</p>}
      <div className="arm2-actions">
        <button type="button" disabled={!draft.file} onClick={() => void previewReply()}>Проверить оригинал ответа</button>
        <button className="arm2-primary" type="button" disabled={!replyReady} onClick={() => void submit()}>{busy ? 'Сохраняем ответ…' : error ? 'Повторить ту же команду' : 'Сохранить ответ и решения'}</button>
        <button type="button" onClick={() => change({file: undefined, reference: undefined, stageId: crypto.randomUUID(), choices: {}})}>Отменить выбор</button>
      </div>
    </fieldset>
    {row.response_file_ids.map(id => <Fragment key={id}>
      <div className="arm2-actions">
        <strong>{referenceLabel(row.response_references?.[id])}</strong>
        {file(id, 'Открыть ответ заказчика')}
        {editable && !row.response_references?.[id] &&
          <button type="button" disabled={busy} onClick={() => editReference(id)}>Указать реквизиты ответа</button>}
      </div>
      {registration?.fileId === id && editor}
    </Fragment>)}
    <button type="button" onClick={() => setHistory(!history)}>История</button>{history && <><History type="APPROVAL" id={row.id}/>{row.decisions.map(d => <details key={d.id}><summary>История решения {d.plate_number}</summary><History type="APPROVAL-ITEM" id={d.id}/></details>)}</>}
  </section>;
}
