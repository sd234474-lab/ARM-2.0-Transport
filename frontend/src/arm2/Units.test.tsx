// @vitest-environment jsdom
import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api, ApiError } from '../api';
import Workspace from './Workspace';
import type { MeasurementGroup, MeasurementUnit } from './api';

vi.mock('../api', async load => ({...await load<typeof import('../api')>(), api: vi.fn()}));

const groupId = 'UNIT-GRP-000001';
const baseId = 'UNIT-000001';
const unitId = 'UNIT-000006';
const base: MeasurementUnit = {id: baseId, name: 'Квадратный метр', group_id: groupId,
  group_name: 'Площадь', symbol: 'м²', version: 1, factor: '1', is_base: true,
  archive_state: 'ACTIVE', group_archive_state: 'ACTIVE'};
const hectare: MeasurementUnit = {...base, id: unitId, name: 'Гектар', symbol: 'га', factor: '10000', is_base: false};

let element: HTMLDivElement, root: ReturnType<typeof createRoot>, group: MeasurementGroup;
const tick = () => new Promise(resolve => setTimeout(resolve, 0));
const listPath = '/arm2/unit-groups';
const unitPath = '/arm2/units/' + unitId;
const groupPath = listPath + '/' + groupId;
const viewOnly = (permission: string) => permission === 'arm2_unit_view';

beforeEach(() => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  element = document.createElement('div');
  document.body.append(element);
  root = createRoot(element);
  group = {id: groupId, name: 'Площадь', version: 1, base_unit_id: baseId, units: [base]};
  vi.mocked(api).mockReset();
});

afterEach(async () => {
  await act(async () => root.unmount());
  element.remove();
  vi.restoreAllMocks();
});

async function mount(path: string, can = (_permission: string) => true) {
  await act(async () => {
    root.render(<MemoryRouter initialEntries={[path]}><Routes>
      <Route path="/arm2/*" element={<Workspace can={can}/>}/>
    </Routes></MemoryRouter>);
    await tick();
  });
}

function link(text: string) {
  const match = [...element.querySelectorAll('a')].find(item => (item.getAttribute('aria-label') ?? item.textContent) === text);
  if (!match) throw Error('Link missing: ' + text);
  return match;
}

function button(text: string) {
  const match = [...element.querySelectorAll('button')].find(item => item.textContent === text);
  if (!match) throw Error('Button missing: ' + text);
  return match;
}

async function click(control: HTMLElement) {
  await act(async () => {control.click(); await tick();});
}

function input(label: string) {
  const match = [...element.querySelectorAll('label')].find(item => item.textContent?.startsWith(label))
    ?.querySelector<HTMLInputElement>('input');
  if (!match) throw Error('Field missing: ' + label);
  return match;
}

async function change(label: string, value: string) {
  await act(async () => {
    const field = input(label);
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(field, value);
    field.dispatchEvent(new Event('input', {bubbles: true}));
    await tick();
  });
}

async function submit() {
  await act(async () => {
    element.querySelector('form')!.dispatchEvent(new Event('submit', {bubbles: true, cancelable: true}));
    await tick();
  });
}

it('opens one directory from ARM2 navigation, expands groups and identifies the protected base', async () => {
  vi.mocked(api).mockImplementation(async path => {
    if (path === listPath) return [group, {...group, id: 'UNIT-GRP-000002', name: 'Длина', units: []}];
    if (path === '/arm2/units/' + baseId) return base;
    throw Error(path);
  });
  const permitted = (name: string) => viewOnly(name) || name === 'arm2_type_view';
  await mount('/arm2', permitted);
  await click(link('Единицы измерения'));
  expect(element.querySelector('h2')?.textContent).toBe('Единицы измерения');
  expect(link('Единицы измерения').getAttribute('aria-current')).toBe('location');
  const section = element.querySelector<HTMLDetailsElement>('details.arm2-unit-group')!;
  expect(section.open).toBe(true);
  await click(section.querySelector('summary')!);
  expect(section.open).toBe(false);
  await click(section.querySelector('summary')!);
  expect(section.open).toBe(true);
  expect(section.querySelector('tbody strong')?.textContent).toBe('Базовая');
  expect(element.textContent).not.toContain('Добавить единицу');
  await click(link(base.name));
  expect(element.textContent).toContain('Базовая единица · коэффициент 1');
  expect(input('Обозначение').disabled).toBe(true);
  expect(element.querySelectorAll('input')).toHaveLength(2);
  expect(element.querySelector('button[type=submit]')).toBeNull();
});

it('creates a group, adds a unit, edits it and displays shared history on reopen', async () => {
  let savedUnit = hectare;
  vi.mocked(api).mockImplementation(async (path, method, body) => {
    if (path === listPath) return method === 'POST' ? group : [group];
    if (path === groupPath) return group;
    if (path === groupPath + '/units') {
      group = {...group, units: [base, savedUnit]};
      return savedUnit;
    }
    if (path === unitPath) {
      if (method === 'PUT') savedUnit = {...savedUnit, ...(body as Partial<MeasurementUnit>), version: 2};
      return savedUnit;
    }
    if (path.startsWith('/arm2/history/UNIT/')) return [{
      event_id: 1, object_type: 'UNIT', operation: 'UPDATED', occurred_at: '2026-12-08T00:00:00Z',
      actor_kind: 'HUMAN', actor_id: '1', source: 'arm2-api-units', version_before: 1, version_after: 2,
    }];
    if (path.startsWith('/arm2/deletion/marks/')) return {mark: null};
    throw Error(path);
  });
  await mount('/arm2/units');
  await click(link('+ Новая группа'));
  await change('Наименование группы', 'Площадь');
  await change('Наименование базовой единицы', 'Квадратный метр');
  await change('Обозначение базовой единицы', 'м²');
  expect(element.querySelectorAll('input')).toHaveLength(3);
  await submit();
  expect(api).toHaveBeenCalledWith(listPath, 'POST', {name: 'Площадь', base_name: 'Квадратный метр', base_symbol: 'м²'});
  expect(element.textContent).toContain('Базовая единица');
  await click(link('← К списку'));
  await click(link('Добавить единицу'));
  await change('Наименование', 'Гектар');
  await change('Обозначение', 'га');
  await change('Коэффициент', '10000');
  await submit();
  expect(api).toHaveBeenCalledWith(groupPath + '/units', 'POST', {name: 'Гектар', symbol: 'га', factor: '10000'});
  await change('Коэффициент', '12000');
  await submit();
  expect(api).toHaveBeenCalledWith(unitPath, 'PUT', {
    expected_version: 1, name: 'Гектар', symbol: 'га', factor: '12000',
  });
  expect(element.textContent).toContain('Сохранено сервером');
  await click(link('← К списку'));
  await click(link('Гектар'));
  expect(input('Коэффициент').value).toBe('12000');
  await click(button('История'));
  expect(element.textContent).toContain('Открыть событие UPDATED');
  expect(element.textContent).toContain('Пометить на удаление');
});

it('keeps entered values after validation or a version conflict and blocks accidental navigation', async () => {
  let response = 422;
  vi.mocked(api).mockImplementation(async (path, method) => {
    if (path === listPath) return [group];
    if (path === unitPath) {
      if (method === 'PUT') throw new ApiError(response, 'Коэффициент или версия изменились');
      return hectare;
    }
    if (path.startsWith('/arm2/deletion/marks/')) return {mark: null};
    throw Error(path);
  });
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
  await mount(unitPath);
  await change('Коэффициент', '-7');
  await submit();
  expect(element.querySelector('[role=alert]')).not.toBeNull();
  expect(input('Коэффициент').value).toBe('-7');
  response = 409;
  await change('Коэффициент', '24,01');
  await submit();
  await click(button('Сравнить с сервером'));
  expect(element.querySelector('[aria-label="Версия на сервере"]')?.textContent).toContain('10000');
  expect(input('Коэффициент').value).toBe('24,01');
  await click(link('← К списку'));
  expect(confirm).toHaveBeenCalled();
  expect(input('Коэффициент').value).toBe('24,01');
  confirm.mockReturnValue(true);
  await click(link('← К списку'));
  expect(element.querySelector('h2')?.textContent).toBe('Единицы измерения');
});
