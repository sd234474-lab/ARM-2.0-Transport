// @vitest-environment jsdom
import {act} from 'react';
import {createRoot} from 'react-dom/client';
import {MemoryRouter, Route, Routes} from 'react-router-dom';
import {afterEach, beforeEach, expect, it, vi} from 'vitest';
import {api} from '../api';
import Workspace from './Workspace';

vi.mock('../api', async load => ({...await load<typeof import('../api')>(), api: vi.fn()}));

const path = '/arm2/territories';
const day = '2026-10-16';
const area = {id: 'TERR-000001', name: 'Север', description: null, display_order: 1, version: 1,
  source_id: 'ARM-AREA-001', valid_from: day, valid_to: null, state: 'ACTIVE', district_periods: []};
const cell = {id: 'CELL-000001', name: 'Лесная', address_description: 'Дома 1–8', description: null,
  source_id: null, display_order: 1, version: 1, valid_from: day, valid_to: null, state: 'ACTIVE',
  territory_periods: [{territory_id: area.id, valid_from: day, valid_to: null}], wialon_periods: []};
let host: HTMLDivElement, root: ReturnType<typeof createRoot>, current: typeof cell;
const settle = () => new Promise(resolve => setTimeout(resolve, 0));

beforeEach(() => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  host = document.createElement('div');
  document.body.append(host);
  root = createRoot(host);
  current = {...cell};
  vi.mocked(api).mockReset();
  vi.mocked(api).mockImplementation(async (resource, method, data) => {
    if (resource.startsWith(path + '?')) return {as_of: day, items: [{...area, cells: [current]}]};
    if (resource === path + '/CELL/' + cell.id && method === 'GET') return current;
    if (resource === path + '/CELL/' + cell.id && method === 'PUT') {
      current = {...current, name: (data as {name: string}).name, version: current.version + 1};
      return current;
    }
    if (resource.includes('/deletion/marks')) return {mark: null, version: current.version};
    throw Error('Unexpected request ' + resource);
  });
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.restoreAllMocks();
});

async function mount(route: string, editable = true) {
  await act(async () => {
    root.render(<MemoryRouter initialEntries={[route]}><Routes><Route path="/arm2/*"
      element={<Workspace can={permission => permission === 'arm2_terr_view' || (editable && permission === 'arm2_terr_edit')}/>}/>
    </Routes></MemoryRouter>);
    await settle();
  });
}

function control<T extends HTMLElement>(tag: string, text: string) {
  const match = [...host.querySelectorAll<T>(tag)].find(item => item.textContent?.trim() === text);
  if (!match) throw Error('Missing control ' + text);
  return match;
}

async function click(element: HTMLElement) {
  await act(async () => {element.click(); await settle();});
}

function input(label: string) {
  const element = [...host.querySelectorAll('label')].find(item => item.textContent?.startsWith(label))
    ?.querySelector<HTMLInputElement>('input');
  if (!element) throw Error('Missing input ' + label);
  return element;
}

async function change(label: string, value: string) {
  await act(async () => {
    const field = input(label);
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(field, value);
    field.dispatchEvent(new Event('input', {bubbles: true}));
    await settle();
  });
}

it('opens the tree, searches by address and navigates to a read-only cell card', async () => {
  await mount(path, false);
  expect(host.querySelector('details')?.open).toBe(false);
  await click(control('summary', 'Север · TERR-000001 · Клеток: 1'));
  expect(host.querySelector('details')?.open).toBe(true);
  await change('Поиск по названию', 'Дома 1');
  expect(vi.mocked(api).mock.calls.some(([resource]) =>
    new URL(resource, 'https://test.invalid').searchParams.get('q') === 'Дома 1')).toBe(true);
  await click(control('a', 'Лесная'));
  expect(input('Название').value).toBe('Лесная');
  expect(host.querySelector('fieldset')?.disabled).toBe(true);
  expect(host.textContent).toContain(cell.id);
});

it('guards an edited card and reopens the committed name', async () => {
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
  await mount(path + '/' + cell.id);
  await change('Название', 'Лесная запад');
  await click(control('a', '← К списку'));
  expect(confirm).toHaveBeenCalledOnce();
  expect(input('Название').value).toBe('Лесная запад');
  await click(control('button', 'Сохранить'));
  expect(input('Название').value).toBe('Лесная запад');
  expect(vi.mocked(api).mock.calls.find(([, method]) => method === 'PUT')?.[2])
    .toMatchObject({name: 'Лесная запад', expected_version: 1});
  await click(control('a', '← К списку'));
  await click(control('a', 'Лесная запад'));
  expect(input('Название').value).toBe('Лесная запад');
});
