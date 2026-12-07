import {useEffect, useRef, useState} from 'react';
import {Link, useNavigate, useParams} from 'react-router-dom';
import {api, ApiError} from '../api';
import {apiUrl} from '../workspace';
import {pageSize} from './api';
import type {CurrentObject, DocumentFile} from './api';
import type {CalibrationState} from './Calibration';
import {openFilePreview} from './filePreviewWindow';
import {plateLabel, VehicleFilterFields, vehicleFilterKeys} from './SearchCatalog';
import {CatalogHeader, ErrorMessage, History, Pagination, ReferenceLabel, useAlive, useLoad} from './shared';
import {useDraftCache, useDraftGuard} from './useDraftGuard';
import type {Can} from './Workspace';

interface Decision {id: string; vehicle_id: string; plate_number: string; volume_m3: number; state: string; version: number; response_file_id: string | null; decided_at: string | null; decided_by: number | null}
interface Approval {id: string; version: number; contract_number_1: string; contract_number_2: string; created_at: string; author_id: number; letter_file_id: string; package_file_id: string; response_file_ids: string[]; files: DocumentFile[]; decisions: Decision[]}
import { DeletionMark } from './Deletion';

const endpoint = '/arm2/approvals';
const stateName = (value: string) => ({PENDING: 'Ожидает ответа', APPROVED: 'Согласовано', REJECTED: 'Отклонено'}[value] ?? value);
const letterLimit = 100;
export default function Approvals({editable}: {editable: boolean}) {
  const [offset, setOffset] = useState(0);
  const result = useLoad(signal => api<Approval[]>(endpoint + '?offset=' + offset, 'GET', undefined, signal), [offset]);
  return <section><CatalogHeader title="Согласование с заказчиком">{editable && <Link className="arm2-create" to="/arm2/approvals/new">Новое письмо</Link>}</CatalogHeader><ErrorMessage error={result.error} retry={result.reload}/>{result.data && <><ul>{result.data.map(row => <li key={row.id}><Link to={'/arm2/approvals/' + row.id}>{row.id} · {row.contract_number_1} / {row.contract_number_2}</Link> · {new Date(row.created_at).toLocaleString('ru-RU')} · Машин: {row.decisions.length}</li>)}</ul>{!result.data.length && <p>Заявок на этой странице нет</p>}<Pagination offset={offset} count={result.data.length} change={setOffset}/></>}</section>;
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
  for (const key of [...vehicleFilterKeys, 'customer']) {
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
        <label className="arm2-field">Решение заказчика<select value={filters.customer || ''} onChange={e => filter({customer: e.target.value})}>
          <option value="">Все решения</option><option value="NOT_APPROVED">Не согласовано</option>
          <option value="NO_DECISION">Нет решения</option><option value="PENDING">Ожидает ответа</option>
          <option value="APPROVED">Согласовано</option><option value="REJECTED">Отклонено</option>
        </select></label>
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
          const state = row.customer.state ? stateName(row.customer.state) : 'Нет решения';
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

interface ReplyDraft {file?: File; stageId: string; key: string; choices: Record<string, string>}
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
  const guard = useDraftGuard(!!draft.file || !!Object.keys(draft.choices).length || busy, () => replies.set("approval:reply:" + row.id, draft), () => replies.delete("approval:reply:" + row.id));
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
    if (inFlight.current || !editable || !draft.file || !Object.keys(draft.choices).length) return;
    if (draft.file.size > 2 * 1024 * 1024) {setError(new ApiError(413, 'Ответ должен быть не больше 2 МиБ')); return;}
    inFlight.current = true; setBusy(true); setError(undefined);
    try {
      await api(path + '/response-stages/' + draft.stageId + '?name=' + encodeURIComponent(draft.file.name), 'PUT', draft.file);
      await api(path + '/response', 'POST', {command_id: draft.key, expected_version: row.version, stage_id: draft.stageId,
        decisions: row.decisions.filter(d => draft.choices[d.vehicle_id]).map(d => ({vehicle_id: d.vehicle_id, expected_version: d.version, state: draft.choices[d.vehicle_id]}))});
      if (alive.current) {guard.current = false; replies.delete("approval:reply:" + row.id); setDraft({stageId: crypto.randomUUID(), key: crypto.randomUUID(), choices: {}}); reload();}
    } catch (error) {if (alive.current) setError(error);}
    finally {inFlight.current = false; if (alive.current) setBusy(false);}
  };
  const file = (id: string, label: string, preview = true) => <span className="arm2-actions" key={id}>{preview && <button type="button" onClick={() => openFilePreview(`${path}/files/${id}/preview`, row.files.find(file => file.id === id)!.stored_name)}>{label}</button>}<a href={apiUrl(`${path}/files/${id}/download`)} download>{preview ? 'Скачать оригинал' : label}</a></span>;
  return <section><header className="arm2-actions"><h2>{row.id}</h2><DeletionMark kind="APPROVAL" id={row.id} version={row.version} editable={editable}/></header><p>Контракты: {row.contract_number_1} / {row.contract_number_2} · Автор {row.author_id} · {new Date(row.created_at).toLocaleString('ru-RU')} · Версия {row.version}</p>
    <div className="arm2-actions">{file(row.letter_file_id, 'Открыть письмо')}{file(row.package_file_id, 'Скачать ZIP со справками', false)}</div>
    <ErrorMessage error={error}/><fieldset disabled={!editable || busy}><table><thead><tr><th>Машина / госномер</th><th>Объём</th><th>Текущее решение</th><th>Принять из ответа</th></tr></thead><tbody>{row.decisions.map(d => <tr key={d.id} id={d.id}><td><Link to={'/arm2/veh/' + d.vehicle_id}>{d.vehicle_id} · {d.plate_number}</Link></td><td>{d.volume_m3} м³</td><td>{stateName(d.state)}{d.decided_at && <small> · {new Date(d.decided_at).toLocaleString('ru-RU')} · Автор {d.decided_by}</small>}</td><td><select aria-label={'Решение ' + d.plate_number} value={draft.choices[d.vehicle_id] ?? ''} onChange={e => {const choices = {...draft.choices}; if (e.target.value) choices[d.vehicle_id] = e.target.value; else delete choices[d.vehicle_id]; setDraft({...draft, choices, key: crypto.randomUUID()});}}><option value="">Не изменять</option><option value="APPROVED">Согласовано</option><option value="REJECTED">Отклонено</option></select><DeletionMark kind="APPROVAL-ITEM" id={d.id} version={d.version} editable={editable}/></td></tr>)}</tbody></table>
    <label>Ответ заказчика (PDF/JPG/PNG, до 2 МиБ)<input type="file" accept=".pdf,.jpg,.jpeg,.png" onChange={e => setDraft({...draft, file: e.target.files?.[0], stageId: crypto.randomUUID(), key: crypto.randomUUID()})}/></label>{draft.file && <p>{draft.file.name}</p>}
    <button type="button" disabled={!draft.file} onClick={() => void previewReply()}>Проверить оригинал ответа</button>
    <button type="button" disabled={!draft.file || !Object.keys(draft.choices).length} onClick={() => void submit()}>{busy ? 'Сохраняем ответ…' : error ? 'Повторить ту же команду' : 'Сохранить ответ и решения'}</button>
    <button type="button" onClick={() => {guard.current = false; replies.delete("approval:reply:" + row.id); setDraft({stageId: crypto.randomUUID(), key: crypto.randomUUID(), choices: {}});}}>Отменить выбор</button>
    </fieldset>{row.response_file_ids.map(id => file(id, 'Открыть ответ заказчика'))}
    <button type="button" onClick={() => setHistory(!history)}>История</button>{history && <><History type="APPROVAL" id={row.id}/>{row.decisions.map(d => <details key={d.id}><summary>История решения {d.plate_number}</summary><History type="APPROVAL-ITEM" id={d.id}/></details>)}</>}
  </section>;
}
