// @vitest-environment jsdom
import {act} from 'react';
import {createRoot} from 'react-dom/client';
import {MemoryRouter, Route, Routes} from 'react-router-dom';
import {afterEach, beforeEach, expect, it, vi} from 'vitest';
import {api, ApiError} from '../api';
import Approvals, {ApprovalRoute, NewApproval} from './Approvals';
import {CalibrationConfirmation, CalibrationSummary} from './Calibration';
import type {FileBundle} from './api';
import {openFilePreview} from './filePreviewWindow';

vi.mock('../api', async original => ({...await original<typeof import('../api')>(), api: vi.fn()}));
vi.mock('./filePreviewWindow', () => ({openFilePreview: vi.fn()}));
let host: HTMLDivElement, root: ReturnType<typeof createRoot>;
const tick = () => new Promise(resolve => setTimeout(resolve, 0));
const ready = {vehicle_id: 'VEH-000001', name: '679HOWO', plate_number: 'Е679РН186', volume_m3: 25,
  vehicle_version: 2, document_id: 'DOCUMENT-000001', document_version: 2, revision_id: 'DOCUMENT-REV-000001',
  file_ids: ['FILE-000001'], confirmed_at: '2026-11-22T08:00:00Z', confirmed_by: 1,
  letter_eligible: true, reasons: [], customer: {state: 'APPROVED', request_id: 'APPROVAL-000001'},
  type_name: 'Самосвал', document: {id: 'DOCUMENT-000001', label: 'Тарировка'},
  work_readiness_notice: 'Полный допуск к работе не подтверждён'};
const can = () => true;
const candidatePage = (items: unknown[], matched = items.length) => ({items, matched});
const request = {id: 'APPROVAL-000001', version: 1, contract_number_1: 'К-1', contract_number_2: 'К-2',
  author_id: 1, created_at: '2026-11-22T08:00:00Z', letter_file_id: 'FILE-000002', package_file_id: 'FILE-000003',
  response_file_ids: [], files: [{id: 'FILE-000002', stored_name: 'Письмо-FILE-000002.pdf', download_name: 'Письмо 22 от 08.12.2026.pdf'}, {id: 'FILE-000003', stored_name: 'Комплект-FILE-000003.zip'}, {id: 'FILE-000004', stored_name: 'Ответ-FILE-000004.png'}], decisions: [
    {id: 'APPROVAL-ITEM-000001', vehicle_id: 'VEH-000001', plate_number: 'Е679РН186', volume_m3: 25, state: 'PENDING', version: 1},
    {id: 'APPROVAL-ITEM-000002', vehicle_id: 'VEH-000002', plate_number: 'А001АА186', volume_m3: 27, state: 'PENDING', version: 1}]};
beforeEach(() => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  host = document.createElement('div'); document.body.append(host); root = createRoot(host);
  vi.mocked(api).mockReset(); vi.mocked(openFilePreview).mockReset();
  vi.spyOn(window, 'confirm').mockReturnValue(true);
});
afterEach(async () => {await act(async () => root.unmount()); host.remove(); vi.restoreAllMocks();});
async function mount(element: React.ReactNode, path = '/new') {
  await act(async () => {root.render(<MemoryRouter initialEntries={[path]}><Routes><Route path="/new" element={element}/><Route path="/arm2/approvals/:id" element={element}/></Routes></MemoryRouter>); await tick();});
}
async function change(input: HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement, value: string) {
  await act(async () => {Object.getOwnPropertyDescriptor(Object.getPrototypeOf(input), 'value')!.set!.call(input, value); input.dispatchEvent(new Event(input instanceof HTMLSelectElement ? 'change' : 'input', {bubbles: true})); await tick();});
}
async function click(text: string) {await act(async () => {[...host.querySelectorAll('button')].find(b => b.textContent === text)!.click(); await tick();});}

it('takes eligibility only from the server and sends one letter with two header numbers; retries the same command', async () => {
  const commands: unknown[] = [];
  vi.mocked(api).mockImplementation(async (path, method, body) => {
    if (path.includes('/candidates')) return candidatePage([ready, {...ready, vehicle_id: 'VEH-000002', name: 'Не готова', letter_eligible: false, reasons: ['Нет подтверждения']}]);
    if (method === 'POST') {commands.push(body); throw new ApiError(503, 'Повторите ту же команду');}
    return request;
  });
  await mount(<NewApproval can={can}/>);
  expect(host.textContent).toContain('Нет подтверждения');
  const checks = host.querySelectorAll<HTMLInputElement>('input[type=checkbox]');
  expect(checks[2].disabled).toBe(true);
  const inputs = host.querySelectorAll<HTMLInputElement>('input:not([type=checkbox])');
  await change(inputs[0], 'К-1'); await change(inputs[1], 'К-2');
  await change(host.querySelectorAll('textarea')[0], 'Тестовый отправитель\nАдрес');
  await change(host.querySelectorAll('textarea')[2], 'Текст согласования.');
  await act(async () => {checks[1].click(); await tick();});
  await click('Выпустить PDF и ZIP'); await click('Повторить ту же команду');
  expect(commands[1]).toEqual(commands[0]);
  expect(commands[0]).toMatchObject({contract_number_1: 'К-1', contract_number_2: 'К-2',
    layout: {sender: 'Тестовый отправитель\nАдрес', body: 'Текст согласования.'},
    vehicles: [{vehicle_id: 'VEH-000001', vehicle_version: 2}]});
  expect(commands[0]).not.toHaveProperty('contract_ids');
});

it('explains a sender validation error in Russian and retains the entered letter', async () => {
  vi.mocked(api).mockImplementation(async path => {
    if (path.includes('/candidates')) return candidatePage([ready]);
    throw new ApiError(422, [{loc: ['body', 'layout', 'sender'], type: 'letter_text_lines', ctx: {max_lines: 32}, input: 'private value'}]);
  });
  await mount(<NewApproval can={can}/>);
  const inputs = host.querySelectorAll<HTMLInputElement>('input:not([type=checkbox])');
  await change(inputs[0], 'К-1'); await change(inputs[1], 'К-2');
  const sender = host.querySelector('textarea')!;
  await change(sender, 'Тестовый отправитель');
  await act(async () => {host.querySelectorAll<HTMLInputElement>('input[type=checkbox]')[1].click(); await tick();});
  await click('Выпустить PDF и ZIP');
  expect(host.querySelector('[role=alert]')?.textContent).toContain('Шапка отправителя: не более 32 строк.');
  expect(host.textContent).not.toContain('private value');
  expect(sender.value).toBe('Тестовый отправитель');
});

it('preserves selection across pages, filters on the server and selects only eligible rows on the page', async () => {
  const first = `/arm2/approvals/candidates/search?offset=0&state=${encodeURIComponent('Действующая')}`;
  const second = first.replace('offset=0', 'offset=100');
  vi.mocked(api).mockImplementation(async path => {
    if (path.includes('customer=NOT_APPROVED')) return candidatePage([
      {...ready, vehicle_id: 'VEH-000101', name: 'Вторая машина', customer: {state: null, request_id: null}},
      {...ready, vehicle_id: 'VEH-000102', name: 'Нет тарировки', letter_eligible: false, document: {id: 'DOCUMENT-000002', label: 'СТС'}},
    ]);
    return path === second ? candidatePage([{...ready, vehicle_id: 'VEH-000101'}], 101) :
      candidatePage(Array.from({length: 100}, (_, index) => ({...ready, vehicle_id: `VEH-${String(index + 1).padStart(6, '0')}`})), 101);
  });
  await mount(<NewApproval can={can}/>);
  const checks = () => host.querySelectorAll<HTMLInputElement>('input[type=checkbox]');
  await act(async () => {checks()[1].click(); await tick();});
  expect(checks()[0].indeterminate).toBe(true);
  await click('Следующая страница');
  expect(api).toHaveBeenCalledWith(second, 'GET', undefined, expect.any(AbortSignal));
  expect(host.textContent).toContain('Выбрано: 1');
  expect(host.textContent).toContain('вне текущей страницы: 1');
  expect([...host.querySelectorAll('button')].find(b => b.textContent === 'Следующая страница')!.disabled).toBe(true);
  const customer = [...host.querySelectorAll('select')].find(select => select.querySelector('option[value="NOT_APPROVED"]'))!;
  await change(customer, 'NOT_APPROVED');
  expect(api).toHaveBeenCalledWith(first + '&customer=NOT_APPROVED', 'GET', undefined, expect.any(AbortSignal));
  await act(async () => {checks()[0].click(); await tick();});
  expect([...checks()].map(input => input.checked)).toEqual([true, true, false]);
  expect(checks()[2].disabled).toBe(true);
  expect(host.textContent).toContain('Выбрано: 2');
  expect(host.querySelector('a[href="/arm2/veh/VEH-000102/documents/DOCUMENT-000002"]')?.getAttribute('target')).toBe('_blank');
  await act(async () => {checks()[0].click(); await tick();});
  expect(host.textContent).toContain('Выбрано: 1');
});

it('shows the retained letter outcome and deletion event when the server replays a completed command', async () => {
  vi.mocked(api).mockImplementation(async path => {
    if (path.includes('/candidates')) return candidatePage([ready]);
    if (path.endsWith('/letter')) return {request_id: request.id, current_object:{state:'DELETED',event_id:6}};
    if (path.endsWith('/history/events/6')) return {changes:{version:{before:1,after:null}}};
    throw Error(path);
  });
  await mount(<NewApproval can={can}/>);
  const inputs = host.querySelectorAll<HTMLInputElement>('input:not([type=checkbox])');
  await change(inputs[0], 'К-1'); await change(inputs[1], 'К-2');
  await act(async () => {host.querySelector<HTMLInputElement>('input[type=checkbox]')!.click(); await tick();});
  await click('Выпустить PDF и ZIP');
  expect(host.textContent).toContain(request.id+' · Объект удалён');
  await click('История удаления');
  expect(api).toHaveBeenCalledWith('/arm2/history/events/6','GET',undefined,expect.any(AbortSignal));
});

it('saves explicit per-machine decisions with one bounded original and reopens through the platform viewer', async () => {
  let saved = false;
  const candidate = {navigate: vi.fn(), close: vi.fn()};
  vi.mocked(openFilePreview).mockReturnValue(candidate);
  vi.mocked(api).mockImplementation(async (path, method) => {
    if (method === 'PUT') return {stage_id: 'stage', stored_name: 'Ответ-FILE-000004.png'};
    if (method === 'POST') {saved = true; return {request_id: request.id};}
    return {...request, version: saved ? 2 : 1, response_file_ids: saved ? ['FILE-000004'] : [],
      decisions: request.decisions.map((row, i) => ({...row, state: saved ? ['APPROVED', 'REJECTED'][i] : 'PENDING'}))};
  });
  await mount(<ApprovalRoute editable/>, '/arm2/approvals/APPROVAL-000001');
  await click('Открыть письмо');
  expect(openFilePreview).toHaveBeenCalledWith('/arm2/approvals/APPROVAL-000001/files/FILE-000002/preview', 'Письмо 22 от 08.12.2026.pdf');
  expect([...host.querySelectorAll('a')].find(link => link.textContent === 'Скачать ZIP со справками')?.getAttribute('href'))
    .toContain('/files/FILE-000003/download?for_dispatch=true');
  const choices = host.querySelectorAll('select'); await change(choices[0], 'APPROVED'); await change(choices[1], 'REJECTED');
  const file = new File(['%PDF-test'], 'Ответ.pdf', {type: 'application/pdf'});
  await act(async () => {const input = host.querySelector<HTMLInputElement>('input[type=file]')!; Object.defineProperty(input, 'files', {value: [file]}); input.dispatchEvent(new Event('change', {bubbles: true})); await tick();});
  await click('Проверить оригинал ответа');
  expect(candidate.navigate).toHaveBeenCalledWith(expect.stringMatching(/\/response-stages\/[^/]+\/preview$/), 'Ответ-FILE-000004.png');
  const save = [...host.querySelectorAll('button')].find(button => button.textContent === 'Сохранить ответ и решения')!;
  expect(save.disabled).toBe(true);
  const labeled = (label: string) => [...host.querySelectorAll('label')].find(item => item.textContent === label)!.querySelector('input')!;
  await change(labeled('Номер ответа'), 'Вх-41'); await change(labeled('Дата ответа'), '2026-12-07');
  await click('Сохранить ответ и решения');
  const sent = vi.mocked(api).mock.calls.find(call => call[0].endsWith('/response') && call[1] === 'POST')!;
  expect(sent[2]).toMatchObject({expected_version: 1, reference: {number:'Вх-41', date:'2026-12-07'}, decisions: [
    {vehicle_id: 'VEH-000001', expected_version: 1, state: 'APPROVED'},
    {vehicle_id: 'VEH-000002', expected_version: 1, state: 'REJECTED'}]});
  expect(host.textContent).toContain('Согласовано'); expect(host.textContent).toContain('Отклонено');
  await click('Открыть ответ заказчика');
  expect(openFilePreview).toHaveBeenCalledWith('/arm2/approvals/APPROVAL-000001/files/FILE-000004/preview', 'Ответ-FILE-000004.png');
  expect(host.querySelector('iframe')).toBeNull();
});

it('shows actual correspondence references and expands a letter with the answer matched to each machine', async () => {
  vi.mocked(api).mockResolvedValue([{
    ...request, letter_reference: {number: 'Исх-12', date: '2026-12-01'},
    response_file_ids: ['FILE-000004', 'FILE-000005'],
    response_references: {
      'FILE-000004': {number: 'Вх-15', date: '2026-12-02'},
      'FILE-000005': {number: 'Вх-16', date: '2026-12-03'},
    },
    decisions: request.decisions.map((row, i) => ({...row, vehicle_name: `Самосвал ${i + 1}`,
      state: i ? 'REJECTED' : 'APPROVED', response_file_id: i ? 'FILE-000005' : 'FILE-000004'})),
  }]);
  await mount(<Approvals editable/>);
  expect(host.querySelector('a[href="/arm2/approvals/APPROVAL-000001"]')?.textContent).toBe('№ Исх-12 от 01.12.2026');
  await click('Показать машины');
  const rows = host.querySelectorAll('table[aria-label="Решения по машинам"] tbody tr');
  expect(rows[0].textContent).toContain('Согласовано№ Вх-15 от 02.12.2026');
  expect(rows[1].textContent).toContain('Отклонено№ Вх-16 от 03.12.2026');
});

it('shows volume as read-only and confirms only after the operator checks the current original', async () => {
  const revision: FileBundle['revisions'][number] = {
    id: ready.revision_id, number: 1, document_id: ready.document_id,
    parent_type: 'VEH', parent_id: ready.vehicle_id, author_id: 1, occurred_at: ready.confirmed_at, source: 'arm2-api-manual',
    files: [{id: 'FILE-000001', position: 0, original_upload_name: 'Справка.pdf', stored_name: 'Тарировка-FILE-000001.pdf',
      extension: 'pdf', media_type: 'application/pdf', sha256: 'a'.repeat(64), size: 100}],
  };
  const bundle: FileBundle = {
    document_id: ready.document_id, document_version: 2, current_revision_id: revision.id,
    display_state: 'Доступен', revisions: [revision], max_files: 32, max_file_bytes: 1000,
  };
  vi.mocked(api).mockImplementation(async (path, method) => {
    if (method === 'POST') return {no_op: false};
    expect(path).toBe('/arm2/veh/VEH-000001/calibration');
    return ready;
  });
  const render = (files: FileBundle) => mount(<><CalibrationSummary vehicleId={ready.vehicle_id}/>
    <CalibrationConfirmation vehicleId={ready.vehicle_id} documentId={ready.document_id} bundle={files} editable blocked={false}/></>);
  await render({...bundle, current_revision_id: null, revisions: []});
  expect(host.textContent).toContain('25 м³'); expect(host.textContent).toContain('Полный допуск');
  expect(host.querySelector('[aria-label="Подтверждение объёма"]')).toBeNull();
  await render(bundle);
  const button = [...host.querySelectorAll('button')].find(b => b.textContent === 'Подтвердить объём')!;
  expect(button.disabled).toBe(true);
  await change(host.querySelector<HTMLInputElement>('input[type=number]')!, '27');
  await act(async () => {host.querySelector<HTMLInputElement>('input[type=checkbox]')!.click(); await tick();});
  expect(button.disabled).toBe(false);
  const nextRevision = {...revision, id: 'DOCUMENT-REV-000002', number: 2};
  await render({...bundle, document_version: 3, current_revision_id: nextRevision.id, revisions: [nextRevision, revision]});
  expect(button.disabled).toBe(true);
  expect(host.querySelector<HTMLInputElement>('input[type=checkbox]')?.checked).toBe(false);
  expect(host.querySelector<HTMLInputElement>('input[type=number]')?.value).toBe('27');
  await act(async () => {host.querySelector<HTMLInputElement>('input[type=checkbox]')!.click(); await tick();});
  await click('Подтвердить объём');
  expect(vi.mocked(api).mock.calls.find(call => call[1] === 'POST')?.[2]).toMatchObject({volume_m3: 27, plate_number: 'Е679РН186',
    vehicle_version: 2, document_id: ready.document_id, document_version: 3, revision_id: nextRevision.id});
  expect(host.textContent).toContain('Тарировка подтверждена');
});
