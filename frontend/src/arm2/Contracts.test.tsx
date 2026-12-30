// @vitest-environment jsdom
import {act} from 'react';
import {createRoot} from 'react-dom/client';
import {MemoryRouter, Route, Routes} from 'react-router-dom';
import {afterEach, beforeEach, expect, it, vi} from 'vitest';
import {api} from '../api';
import Workspace from './Workspace';

vi.mock('../api', async load => ({...await load<typeof import('../api')>(), api: vi.fn()}));

const contract = {id: 'CONTRACT-000001', name: 'Испытательный договор', display_name: 'Испытательный договор',
  kind: 'MK', number: 'СИНТ-1', archive_state: 'ACTIVE', version: 7};
const revision = {id: 'CONTRACT-REV-000001', version: 5, state: 'DRAFT', basis_kind: 'ORIGINAL',
  document_date: '2026-01-01', effective_from: '2026-01-01'};
const path = '/arm2/contract/' + contract.id;
const revisionPath = path + '/revisions/' + revision.id;
let host: HTMLDivElement, root: ReturnType<typeof createRoot>;

beforeEach(() => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  host = document.createElement('div');
  document.body.append(host);
  root = createRoot(host);
  vi.mocked(api).mockReset();
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

async function mount(location: string, permissions: string[]) {
  await act(async () => {
    root.render(<MemoryRouter initialEntries={[location]}>
      <Routes><Route path="/arm2/*" element={<Workspace can={permission => permissions.includes(permission)}/>}/></Routes>
    </MemoryRouter>);
  });
}

async function click(label: string) {
  const button = [...host.querySelectorAll('button')].find(item => item.textContent?.trim() === label);
  if (!button) throw Error('Кнопка отсутствует · ' + label);
  await act(async () => button.click());
}

async function input(label: string, value: string) {
  const field = [...host.querySelectorAll('label')].find(item => item.textContent === label)?.querySelector('input');
  if (!field) throw Error('Поле отсутствует · ' + label);
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(field, value);
    field.dispatchEvent(new Event('input', {bubbles: true}));
  });
}

it('opens a named contract and saves stage terms with both expected versions', async () => {
  vi.mocked(api).mockImplementation(async (route, method) => {
    if (route === path) return contract;
    if (route === path + '/revisions') return [revision];
    if (route.startsWith(revisionPath + '/conditions/stages?')) return {items: [], matched: 0};
    if (route === revisionPath + '/conditions' && method === 'POST') return {contract_version: 8, revision_version: 6};
    throw Error('Unexpected mocked route');
  });
  await mount(path, ['arm2_contract_view', 'arm2_contract_edit']);
  expect(host.textContent).toContain(contract.name);
  await click('Этапы');
  expect(host.textContent).toContain('Основной договор');
  expect(host.textContent).not.toContain('CONTRACT-REV-');
  await click('Добавить условие');
  await input('Название', 'Январь');
  await input('Источник в документе', 'Приложение 1');
  await input('Действует с', '2026-01-01');
  await input('Действует до (не включая)', '2026-02-01');
  await input('Номер', '1');
  await input('Стоимость этапа, ₽', '12,50');
  await click('Сохранить');
  expect(api).toHaveBeenCalledWith(revisionPath + '/conditions', 'POST', {
    contract_version: 7, expected_version: 5, group: 'stages',
    identity: {name: 'Январь', number: '1'},
    values: {source_locator: 'Приложение 1', valid_from: '2026-01-01', valid_to: '2026-02-01', approved_amount: '12.50'},
  });
});

it('shows preview without granting the view-only operator approval or editing', async () => {
  vi.mocked(api).mockImplementation(async route => {
    if (route === path) return contract;
    if (route.startsWith(path + '/revisions?')) return [revision];
    if (route === revisionPath + '/preview') return {
      total: '12.50', signed_amount: '12.500', stage_count: 1, rate_count: 1, matches_signed_amount: true,
    };
    throw Error('Unexpected mocked route');
  });
  await mount(path + '?tab=revisions', ['arm2_contract_view']);
  await click('Основной договор от 01.01.2026');
  await click('Проверить расчёт');
  expect(host.textContent).toContain('Расчётная сумма12.50');
  expect(host.textContent).not.toContain('Утвердить редакцию');
  expect(host.textContent).not.toContain('Изменить реквизиты');
});
