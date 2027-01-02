import { createContext, Fragment, useContext, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api, ApiError } from '../api';
import type { ObjectType } from './api';
import type { Can } from './Workspace';
import { CatalogHeader, ErrorMessage, History, Pagination, useAlive, useLoad } from './shared';

export const DeletionPermissions = createContext<Can>(() => false);

const endpoint = '/arm2/deletion';
type ObjectKey = {object_type: ObjectType; object_id: string};
type Mark = ObjectKey & {name: string; path: string | null; mark: string | null; version: number};
type Dependency = {target_id: string; purpose: 'ACTIVE_DOMAIN' | 'OPEN_OPERATION' | 'HISTORY' | 'OWNED' | 'UNKNOWN';
  object_type?: string; object_id?: string; name?: string; path?: string; at?: string;
  blocking: boolean; reason: string; selectable?: Mark};
type Preview = {id: string; objects: Record<string, Mark>; dependencies: Dependency[]; can_execute: boolean};
type CheckedSet = {result: Preview; fresh: boolean};
type Cleanup = {object_id: string; state: string; failure?: {message: string}};
type Receipt = {id: string; state: 'CHECKED' | 'COMPLETED' | 'FILES_PENDING' | 'FILES_BLOCKED' | 'RESTRICTED'; executed_at: string; objects: Mark[]; cleanup: Cleanup[]; can_retry: boolean};
type Page<T> = {items: T[]; has_more: boolean};
const markUrl = (kind: string, id: string) => `${endpoint}/marks/${encodeURIComponent(kind)}/${encodeURIComponent(id)}`;
const saveMark = (kind: string, id: string, version: number, previous: string | null, marked: boolean) =>
  api<Mark>(markUrl(kind, id), 'PUT', {expected_version: version, expected_mark: previous, marked});

export function DeletionMark({kind, id, version, editable}: {kind: string; id?: string; version?: number; editable: boolean}) {
  const can = useContext(DeletionPermissions);
  return id && version && editable && can('arm2_delete_mark')
    ? <MarkControl kind={kind} id={id} version={version}/> : null;
}

function MarkControl({kind, id, version}: {kind: string; id: string; version: number}) {
  const path = markUrl(kind, id);
  const result = useLoad(signal => api<Mark>(path, 'GET', undefined, signal), [path, version]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const alive = useAlive();
  const change = async () => {
    if (!result.data) return;
    setBusy(true);
    setError(null);
    try {
      await saveMark(kind, id, version, result.data.mark, !result.data.mark);
      if (alive.current) result.reload();
    } catch (failure) {
      if (alive.current) { setError(failure); result.reload(); }
    } finally {
      if (alive.current) setBusy(false);
    }
  };
  return <span className="arm2-deletion-mark">
    {result.data && <button type="button" disabled={busy || result.loading} aria-pressed={!!result.data.mark}
      onClick={() => void change()}>{result.data.mark ? 'Снять пометку удаления' : 'Пометить на удаление'}</button>}
    <ErrorMessage error={error || result.error} retry={result.reload}/>
  </span>;
}

const keyOf = (object: ObjectKey) => `${object.object_type}:${object.object_id}`;
const businessLabel = (kind: string) => kind === 'WORK' || kind === 'CONTRACT' || kind.startsWith('CONTRACT-');
const labelOf = (row: Mark) => businessLabel(row.object_type) ? row.name
  : row.name === row.object_id ? row.object_id : `${row.name} · ${row.object_id}`;
const batchLimit = 100;
const objectTypes: Record<string, string> = {
  WORK: 'Вид работ',
  CONTRACT: 'Договор',
  'CONTRACT-REV': 'Редакция договора', 'CONTRACT-STAGE': 'Этап договора', 'CONTRACT-AREA': 'Договорная территория',
  'CONTRACT-OP': 'Физический показатель', 'CONTRACT-OP-VALUE': 'Объём работ', 'CONTRACT-RC': 'Расчётная строка',
  'CONTRACT-ALLOC': 'Передача работ', 'CONTRACT-CELL-VER': 'Распределение по клеткам',
  'CONTRACT-CELL-ITEM': 'Клетка в распределении',
  UNIT: 'Единица измерения', 'UNIT-GRP': 'Группа единиц',
  TERR: 'Территория', CELL: 'Клетка',
  VEH: 'Машина', TYPE: 'Тип техники', CP: 'Контрагент', ORG: 'Организация', CPREP: 'Представитель контрагента',
  ORGREP: 'Представитель организации', 'DOC-KIND': 'Тип документа', DOCUMENT: 'Документ',
  APPROVAL: 'Согласование', 'APPROVAL-ITEM': 'Решение по машине',
};

type Blocker = {anchor: string; item: Dependency; targets: string[]};

function reviewRows(dependencies: Dependency[], selection: Mark[]) {
  const targets = new Set(selection.map(row => row.object_id));
  const grouped = new Map<string, Blocker>();
  const details = new Map<string, Dependency[]>();
  for (const [index, item] of dependencies.entries()) {
    if (!targets.has(item.target_id)) continue;
    if (!item.blocking) {
      const current = details.get(item.target_id) ?? [];
      current.push(item);
      details.set(item.target_id, current);
      continue;
    }
    const identity = item.selectable ? keyOf(item.selectable)
      : item.object_id ? `${item.object_type ?? item.purpose}:${item.object_id}` : `dependency:${index}`;
    const blocker = grouped.get(identity) ?? {anchor: `deletion-blocker-${index}`, item, targets: []};
    if (!blocker.targets.includes(item.target_id)) blocker.targets.push(item.target_id);
    if (item.selectable && !blocker.item.selectable) blocker.item = item;
    grouped.set(identity, blocker);
  }
  return {blockers: [...grouped.values()], details};
}

const dependencyName = (item: Dependency) => item.name ?? item.selectable?.name ?? item.object_id ?? 'Связанный объект';

function DependencyLink({item}: {item: Dependency}) {
  const path = item.path ?? item.selectable?.path;
  return path ? <Link to={path} target="_blank" rel="noopener noreferrer" className="arm2-deletion-link">
    {dependencyName(item)}</Link> : <>{dependencyName(item)}</>;
}

function blockerReason(item: Dependency) {
  if (item.object_type === 'APPROVAL') return 'Связь с выпущенным согласованием. Проверьте состав письма перед выбором.';
  if (item.object_type === 'APPROVAL-ITEM') return 'Решение по машине удаляется вместе с согласованием.';
  return item.reason;
}

function DeletionDetails({items}: {items: Dependency[]}) {
  if (!items.length) return null;
  const history = items.filter(item => item.purpose === 'HISTORY');
  const related = items.filter(item => item.purpose !== 'HISTORY');
  const groups = [
    {label: 'История сохраняется', items: history, showReason: false},
    {label: 'Обрабатываются в составе набора', items: related, showReason: true},
  ];
  return <details className="arm2-deletion-details">
    <summary>{[
      history.length && `История сохранится · ${history.length}`,
      related.length && `Обрабатывается с набором · ${related.length}`,
    ].filter(Boolean).join(' / ')}</summary>
    {groups.map(group => !!group.items.length && <section key={group.label}>
      <strong>{group.label}</strong>
      <ul aria-label={group.label}>
        {group.items.map((item, index) => <li key={index}><DependencyLink item={item}/>
          {item.at && <> · <time dateTime={item.at}>{new Date(item.at).toLocaleString('ru-RU')}</time></>}
          {group.showReason && <> · {item.reason}</>}</li>)}
      </ul>
    </section>)}
  </details>;
}
const states = {
  CHECKED: 'Набор проверен',
  RESTRICTED: 'Текущие права ограничивают доступ к составу набора',
  COMPLETED: 'Удаление завершено',
  FILES_PENDING: 'Записи удалены. Очистка файлов продолжается',
  FILES_BLOCKED: 'Записи удалены. Часть файлов требует сверки хранилища',
};

export default function Deletion() {
  const can = useContext(DeletionPermissions);
  const [offset, setOffset] = useState(0);
  const [journalOffset, setJournalOffset] = useState(0);
  const [selected, setSelected] = useState<Record<string, Mark>>({});
  const [checked, setChecked] = useState<CheckedSet>();
  const [showReceipt, setShowReceipt] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const marks = useLoad(signal => api<Page<Mark>>(`${endpoint}/marks?offset=${offset}`, 'GET', undefined, signal), [offset]);
  const journal = useLoad(signal => api<Page<Receipt>>(`${endpoint}/batches?offset=${journalOffset}`, 'GET', undefined, signal), [journalOffset]);
  const selection = Object.values(selected);
  const pageRows = marks.data?.items ?? [];
  const rows = [...new Map([...selection, ...pageRows].map(row => [keyOf(row), row])).values()];
  const preview = checked?.result;
  const {blockers, details} = reviewRows(preview?.dependencies ?? [], selection);
  const invalidate = () => setChecked(previous => previous && {...previous, fresh: false});
  const change = (row: Mark, included: boolean) => {
    invalidate();
    setSelected(previous => {
      const next = {...previous};
      if (included) next[keyOf(row)] = row;
      else delete next[keyOf(row)];
      return next;
    });
  };
  const selectPage = () => {
    invalidate();
    setSelected(previous => {
      const additional = pageRows.filter(row => !previous[keyOf(row)])
        .slice(0, batchLimit - Object.keys(previous).length);
      return {...previous, ...Object.fromEntries(additional.map(row => [keyOf(row), row]))};
    });
  };
  const check = async () => {
    setBusy(true);
    setError(null);
    invalidate();
    try {
      const result = await api<Preview>(endpoint + '/preview', 'POST',
        {objects: selection.map(({object_id, object_type}) => ({object_id, object_type}))});
      setChecked({result, fresh: true});
    } catch (failure) {
      setError(failure);
    } finally {
      setBusy(false);
    }
  };
  const add = async (row: Mark) => {
    if (row.mark) {
      change(row, true);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const marked = await saveMark(row.object_type, row.object_id, row.version, null, true);
      setChecked(previous => previous && {...previous, result: {...previous.result,
        dependencies: previous.result.dependencies.map(item =>
          item.selectable && keyOf(item.selectable) === keyOf(marked) ? {...item, selectable: marked} : item),
      }});
      change(marked, true);
    } catch (failure) {
      setError(failure);
    } finally {
      marks.reload();
      setBusy(false);
    }
  };
  const execute = async () => {
    if (!checked?.fresh || !preview?.can_execute || !window.confirm(`Физически удалить выбранные записи (${selection.length})?`)) return;
    setBusy(true);
    setError(null);
    try {
      await api(`${endpoint}/batches/${preview.id}/execute`, 'POST', {confirmed: true});
      setShowReceipt(preview.id);
      setSelected({});
      marks.reload();
      journal.reload();
    } catch (failure) {
      setError(failure);
      // The batch receipt resolves a lost answer without executing a second removal.
      setShowReceipt(preview.id);
      marks.reload();
      journal.reload();
    } finally {
      setChecked(undefined);
      setBusy(false);
    }
  };
  return <section className="arm2-deletion">
    <CatalogHeader title="Удаление объектов">
      {rows.length > 0 && <button type="button" onClick={selectPage}
        disabled={busy || selection.length >= batchLimit || !pageRows.some(row => !selected[keyOf(row)])}>
        {offset || marks.data?.has_more ? 'Выбрать все на странице' : 'Выбрать все помеченные'}
      </button>}
      {selection.length > 0 && <button type="button" disabled={busy} onClick={() => {
        setSelected({}); setChecked(undefined);
      }}>Снять выбор</button>}
      <button type="button" className={checked?.fresh && preview?.can_execute ? undefined : 'arm2-create'}
        onClick={() => void check()} disabled={busy || !selection.length}>
        {checked && !checked.fresh ? 'Перепроверить набор' : 'Проверить набор'} · {selection.length}
      </button>
      {can('arm2_delete_execute') && checked?.fresh && preview?.can_execute &&
        <button type="button" className="arm2-create" disabled={busy} onClick={() => void execute()}>
          Подтвердить удаление · {selection.length}
        </button>}
    </CatalogHeader>
    <ErrorMessage error={error}/>
    <ErrorMessage error={marks.error} retry={marks.reload}/>
    {marks.loading && <p role="status">Загружаем помеченные объекты…</p>}
    {(selection.length > 0 || checked) && <p className="arm2-deletion-status" role="status">
      <strong>В наборе {selection.length}{selection.length === batchLimit && ` из ${batchLimit}`}</strong>
      {checked && <span>{!checked.fresh ? 'Состав изменён. Выберите все нужные записи и перепроверьте набор.'
        : blockers.length ? `Зависимостей, требующих решения: ${blockers.length}`
        : preview?.can_execute ? 'Набор можно удалить после подтверждения.' : 'Блокирующих связей нет.'}</span>}
    </p>}
    {rows.length ? <div className="arm2-table arm2-deletion-table"><table>
      <thead><tr><th scope="col">Выбор</th><th scope="col">Объект</th><th scope="col">Перед удалением</th></tr></thead>
      <tbody>{rows.map(row => {
        const key = keyOf(row);
        const included = !!selected[key];
        const wasChecked = included && !!preview?.objects[row.object_id];
        const linked = included ? blockers.filter(item => item.targets.includes(row.object_id)) : [];
        const unresolved = linked.filter(({item}) => !item.selectable || !selected[keyOf(item.selectable)]).length;
        const supporting = wasChecked ? details.get(row.object_id) ?? [] : [];
        return <Fragment key={key}>
          <tr>
            <td><input type="checkbox" aria-label={`Выбрать ${labelOf(row)}`} checked={included}
              disabled={busy || (selection.length >= batchLimit && !included)}
              onChange={event => change(row, event.target.checked)}/></td>
            <td>{row.path ? <Link to={row.path} target="_blank" rel="noopener noreferrer">{row.name}</Link> : row.name}
              <small>{objectTypes[row.object_type]}{!businessLabel(row.object_type) && row.name !== row.object_id && ` · ${row.object_id}`}</small></td>
            <td>{included && (!wasChecked ? 'Ожидает проверки' : unresolved
              ? <strong className="arm2-deletion-blocked">Требуют решения · {unresolved}</strong>
              : checked?.fresh ? 'Блокирующих связей нет' : 'Перепроверьте набор')}</td>
          </tr>
          {!!(linked.length || supporting.length) && <tr className="arm2-deletion-children"><td colSpan={3}>
            {!!linked.length && <details open>
              <summary>Связанные объекты</summary>
              <ul className="arm2-deletion-blockers" aria-label={`Блокирующие связи: ${labelOf(row)}`}>
                {linked.map(({anchor, item, targets}) => {
                  const available = item.selectable;
                  const inSet = !!available && !!selected[keyOf(available)];
                  const linkedId = item.object_id ?? available?.object_id;
                  const type = available?.object_type ?? item.object_type;
                  const typeLabel = type && objectTypes[type];
                  const metadata = [typeLabel, linkedId !== dependencyName(item) && linkedId].filter(Boolean).join(' · ');
                  return targets[0] !== row.object_id
                    ? <li key={anchor}><a href={`#${anchor}`} onClick={() => {
                      const panel = document.getElementById(anchor)?.closest('details');
                      if (panel) panel.open = true;
                    }}>{dependencyName(item)}</a> · {inSet ? 'в наборе' : 'перейти к выбору'}</li>
                    : <li key={anchor} id={anchor}>
                      <div className="arm2-deletion-decision">
                        <strong><DependencyLink item={item}/></strong>
                        {available && can('arm2_delete_mark') && <label>
                          <input type="checkbox" checked={inSet}
                            aria-label={`Включить в набор ${labelOf(available)}`}
                            disabled={busy || (!inSet && selection.length >= batchLimit)}
                            onChange={event => event.target.checked ? void add(available) : change(available, false)}/>
                          {inSet ? 'В наборе' : available.mark ? 'Включить в набор' : 'Пометить и включить'}
                        </label>}
                      </div>
                      {(metadata || item.at) && <small>{metadata}{metadata && item.at && ' · '}
                        {item.at && <time dateTime={item.at}>{new Date(item.at).toLocaleString('ru-RU')}</time>}</small>}
                      <small>{blockerReason(item)}</small>
                      {targets.length > 1 && <small>Также мешает: {targets.slice(1).map(id => preview?.objects[id]?.name ?? id).join(', ')}</small>}
                    </li>;
                })}
              </ul>
            </details>}
            <DeletionDetails items={supporting}/>
          </td></tr>}
        </Fragment>;
      })}</tbody>
    </table></div> : marks.data && <p>Помеченных объектов нет.</p>}
    {!!(offset || marks.data?.has_more) && <Pagination offset={offset} count={marks.data?.has_more ? batchLimit : 0} change={setOffset}/>}
    {showReceipt && <DeletionReceipt key={showReceipt} id={showReceipt} close={() => setShowReceipt(undefined)}/>}
    <details className="arm2-deletion-journal"><summary>Журнал удаления</summary>
      <ErrorMessage error={journal.error} retry={journal.reload}/>
      {journal.data && (journal.data.items.length ? <ul>{journal.data.items.map(item => <li key={item.id}>
        <button type="button" onClick={() => setShowReceipt(item.id)}>
          {new Date(item.executed_at).toLocaleString('ru-RU')} · {item.objects.length}
        </button></li>)}</ul> : <p>Удалённых наборов пока нет.</p>)}
      {!!(journalOffset || journal.data?.has_more) && <Pagination offset={journalOffset}
        count={journal.data?.has_more ? batchLimit : 0} change={setJournalOffset}/>}
    </details>
  </section>;
}

function DeletedHistory({row}: {row: Mark}) {
  const [open, setOpen] = useState(false);
  return <details onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>{labelOf(row)} · История</summary>
    {open && <History type={row.object_type} id={row.object_id}/>}
  </details>;
}

function DeletionReceipt({id, close}: {id: string; close: () => void}) {
  const can = useContext(DeletionPermissions);
  const result = useLoad(signal => api<Receipt>(`${endpoint}/batches/${id}`, 'GET', undefined, signal), [id]);
  const {reload, data} = result;
  const [error, setError] = useState<unknown>(null);
  const [retrying, setRetrying] = useState(false);
  useEffect(() => {
    if (!data?.cleanup.some(row => row.state === 'QUEUED' || row.state === 'RUNNING')) return;
    const timer = window.setTimeout(reload, 4000);
    return () => window.clearTimeout(timer);
  }, [data, reload]);
  const retry = async () => {
    setRetrying(true);
    setError(null);
    try { await api(`${endpoint}/batches/${id}/retry`, 'POST'); reload(); }
    catch (failure) {
      setError(failure);
      if (failure instanceof ApiError && failure.status === 403) reload();
    }
    finally { setRetrying(false); }
  };
  return <section aria-label="Протокол удаления">
    <CatalogHeader title="Протокол удаления"><button type="button" onClick={close}>Закрыть протокол</button></CatalogHeader>
    <ErrorMessage error={error || result.error} retry={reload}/>
    {data && <><p role="status">{states[data.state]}</p>
      {data.state === 'CHECKED' && <p>База данных не зафиксировала удаление этого набора.</p>}
      {data.state !== 'CHECKED' && data.objects.map(row => <DeletedHistory key={row.object_id} row={row}/>)}
      {!!data.cleanup.length && <ul>{data.cleanup.map((row, index) => <li key={index}>
        {row.object_id} · {row.failure?.message ?? (row.state === 'SUCCEEDED' ? 'Убран из защищённого хранилища' : 'Ожидает очистки')}
      </li>)}</ul>}
      {data.can_retry && can('arm2_delete_execute') &&
        <button type="button" disabled={retrying} onClick={() => void retry()}>Повторить сверку файлов</button>}
      <button type="button" onClick={reload}>Обновить состояние</button>
    </>}
  </section>;
}
