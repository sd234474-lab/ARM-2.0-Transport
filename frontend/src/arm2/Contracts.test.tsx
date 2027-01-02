// @vitest-environment jsdom
import {act} from 'react';
import {createRoot} from 'react-dom/client';
import {MemoryRouter, Route, Routes} from 'react-router-dom';
import {afterEach, beforeEach, expect, it, vi} from 'vitest';
import {api, ApiError} from '../api';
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

const quantities = revisionPath + '/matrix';
const value = (id: string, value: string | null) => ({id, value, from: '2026-01-01', to: '2026-02-01'});
const model = {
  day: '2026-01-01', contract: contract.number,
  areas: [{id: 'a', name: 'Участок А'}, {id: 'b', name: 'Участок Б'}, {id: 'c', name: 'Участок В'}],
  rows: [
    {position: '1', name: 'Площадь', unit: 'м²', values: {a: value('v1', '1234.1'), b: value('v2', '0.2'), c: value('v3', '0')}},
    {position: '2', name: 'Длина', unit: 'м', values: {a: value('v4', null)}},
  ],
};
async function openMatrix(respond: (route: string) => unknown) {
  vi.mocked(api).mockImplementation(async route => {
    if (route === path) return contract;
    if (route === path + '/revisions') return [{...revision, state: 'APPROVED'}];
    if (route === quantities + '?day=2026-01-01') return model;
    return respond(route);
  });
  await mount(path + '?tab=quantities', ['arm2_contract_view']);
}
const cells = () => [...host.querySelectorAll<HTMLButtonElement>('.op-scroll td button')];
const panel = () => host.querySelector<HTMLElement>('.op-layout aside')!;
const texts = () => cells().map(b => b.textContent?.replace(/\s/g, ''));

it('filters exact decimal totals, separates zero from absence and retains the grid context', async () => {
  await openMatrix(() => { throw Error('Unexpected detail'); });
  expect(api).toHaveBeenCalledTimes(3);
  expect(texts()).toEqual(['1234,1', '0,2', '0', '1234,3', '—', '—', '—', '—']);
  await act(async () => cells()[4].click());
  expect(panel().textContent).toContain('Нет значения');
  expect(api).toHaveBeenCalledTimes(3);
  await click('Закрыть');
  const search = host.querySelector<HTMLInputElement>('.op-controls input')!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(search, 'площ');
    search.dispatchEvent(new Event('input', {bubbles: true}));
    host.querySelectorAll<HTMLInputElement>('.op-controls input[type=checkbox]')[1].click();
  });
  expect(texts()).toEqual(['1234,1', '0', '1234,1', '1234,3']);
  const button = cells()[2];
  const scroll = host.querySelector<HTMLElement>('.op-scroll')!;
  scroll.scrollLeft = 125;
  button.focus();
  expect(button.type).toBe('button');
  // Keyboard activation of a native button produces a click without a pointer.
  await act(async () => {button.dispatchEvent(new MouseEvent('click', {detail: 0, bubbles: true}));});
  expect(panel().parentElement).toBe(scroll.parentElement);
  expect(panel().textContent).not.toContain('Участок Б');
  expect(document.activeElement).toBe(panel());
  await act(async () => {panel().dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}));});
  await new Promise(resolve => requestAnimationFrame(resolve));
  expect(document.activeElement).toBe(button);
  expect(scroll.scrollLeft).toBe(125);
  expect(search.value).toBe('площ');
  await click('Сбросить');
  expect(texts()).toHaveLength(8);
});

it('switches historical projections and price positions without leaking data to a neighbouring cell', async () => {
  await openMatrix(route => {
    if (route.includes('/v2/')) return {versions: []};
    if (route.includes('/v1/rates')) return [{stage: 'Этап 2', position: '17', factor: '1/2', contribution: '12341/20',
      unit: 'м²', name: 'Зимняя уборка', method: 'WEIGHTED_SUM_OP', volume: '1235', formula: [],
      from: '2026-01-01', to: '2026-02-01', multiple: '2', basis: '617.5', tariff: '2', amount: '2470'}];
    const past = route.endsWith('&version_id=old');
    return {selected: past ? 'old' : 'new', versions: ['new', 'old'].map(id => ({
      id, current: id === 'new', state: id === 'new' ? 'APPROVED' : 'HISTORICAL', certainty: 'REFINED',
      method: 'SHARES', from: '2026-01-01', to: '2026-02-01',
    })), items: [{name: past ? 'Прежняя' : 'Север', volume: '12341/20', share: '1/2'}],
    allocated: '12341/20', remaining: '12341/20', complete: false};
  });
  await act(async () => cells()[0].click());
  expect(panel().textContent).toContain('Север');
  expect(panel().textContent).toContain('31.01.2026');
  expect(panel().textContent).toContain('Остаток 617,05');
  const select = panel().querySelector('select')!;
  await act(async () => {select.value = 'old'; select.dispatchEvent(new Event('change', {bubbles: true}));});
  expect(panel().textContent).toContain('Прежняя');
  await click('В расчёте цены');
  expect(panel().textContent).toContain('× 0,5 = 617,05');
  panel().querySelector('summary')!.click();
  expect(panel().querySelector('details')!.open).toBe(true);
  await click('Назад к объёму');
  expect(panel().querySelector('details')!.open).toBe(false);
  await act(async () => cells()[1].click());
  expect(panel().textContent).toContain('Распределение не задано');
  expect(panel().textContent).not.toMatch(/Север|Прежняя|Зимняя/);
});

it('offers retry on failure and distinguishes forbidden cell data', async () => {
  let first = true;
  await openMatrix(() => {
    if (first) {first = false; throw new ApiError(503, 'Недоступно');}
    throw new ApiError(403, 'Отказ');
  });
  await act(async () => cells()[0].click());
  await click('Повторить');
  expect(panel().textContent).toContain('Нет доступа');
  expect(panel().textContent).not.toContain('не задано');
});

it('раскрывает стоимость и отправляет правку в предварительный расчёт',async()=>{
  const Tree=(await import('./PriceTree')).default;
  const amount={calc:'12.5',signed:'12.5',delta:'0',before:null,change:null};
  const line={id:1,position:'1',work:'Работа',name:'Позиция',source:'Лист',unit:'м²',volume:amount,basis:amount,
    tariff:'1',raw_cost:'12.5',amount,formula:[],editable:true,match:true,periods:[{id:1,start:'2026-01-01',end:'2026-02-01'}],scales:[2,2,2]};
  const data={amount,match:true,stages:[{name:'Этап',number:'1',amount,match:true,lines:[line]}]};
  vi.mocked(api).mockImplementation(async(_path,method)=>method==='POST'?{before:data,after:data}:data);
  await act(async()=>root.render(<Tree path={revisionPath+'/price'} edit={{version:5,contract:7,approve:true,changed:vi.fn()}}/>));
  expect(host.textContent).toContain('По расчёту');
  for(const text of ['Этап','Работа','Позиция','Изменить условия черновика']){
    const s=[...host.querySelectorAll('summary')].find(x=>x.textContent?.includes(text))!;
    await act(async()=>s.click());
    expect(s.parentElement?.hasAttribute('open')).toBe(true);
  }
  const input=host.querySelectorAll('fieldset input')[0];
  await act(async()=>{
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value')!.set!.call(input,'14');
    input.dispatchEvent(new Event('input',{bubbles:true}));
  });
  await act(async()=>{await new Promise(resolve=>setTimeout(resolve,480))});
  expect(vi.mocked(api).mock.calls.at(-1)?.[2]).toMatchObject({fields:{basis:'14'},save:false});
  expect(host.textContent).toContain('Стало');
  await click('Отмена');
  expect(host.textContent).not.toContain('Стало');
});

it('keeps the territory, period and document total while inspecting a linked price',async()=>{
  const Tree=(await import('./PriceTree')).default;
  const amount={calc:'12',signed:'12',delta:'0',before:null,change:null};
  const day='2026-01-03';
  const line={id:1,position:'1',work_id:'w',work:'Работа',name:'Позиция',source:'Лист',unit:'м²',volume:amount,basis:amount,
    tariff:'1',raw_cost:'12',amount,formula:[],editable:false,match:true,periods:[{id:1,start:'2026-01-01',end:'2026-02-01'}],scales:[2,2,2]};
  const data={amount,match:true,stages:[{name:'Этап',number:'1',amount,match:true,lines:[line]}]};
  const target={contract:'other',revision:'second',term:1,number:'Пример',volume:'7',cost:'7'};
  const columns=['Запад','Восток'].map((name,i)=>{
    const value=i?'5':'7';
    return {id:String(i),name,methods:[],links:[target],base:value,volume:value,cost:value,
      parts:[{op:'a',id:'1',name:'Площадь',unit:'м²',factor:'1',value,contribution:value},
        {op:'b',id:'2',name:'Пусто',unit:'м²',factor:'1',value:i?'0':null,contribution:i?'0':null}]};
  });
  const total={physical:{},cost:'12'};
  const ledger={id:1,source:target,columns,total,subset:{physical:{},cost:'7'},day,unit:'м²',outgoing:[]};
  const base=revisionPath+'/price';
  vi.mocked(api).mockImplementation(async route=>{
    if(route.includes('/price?history=false'))return data;
    if(route.includes('/ledger?'))return [ledger];
    if(route.includes('/price/1?'))return {areas:columns,complete:true,cells:[]};
    throw Error('Unexpected request');
  });
  await act(async()=>root.render(<Tree path={base} focus={1} day={day}/>));
  const table=()=>host.querySelector('.rc-scroll')!;
  expect(table().textContent).toContain('Восток');
  const empty=table().querySelectorAll('tbody tr')[2];
  expect([...empty.querySelectorAll('button')].map(x=>x.textContent)).toEqual(['—','0']);
  await click('Запад');
  const select=host.querySelector<HTMLSelectElement>('[aria-label="Участок"]')!;
  await act(async()=>{select.value='0';select.dispatchEvent(new Event('change',{bubbles:true}))});
  expect(table().textContent).not.toContain('Восток');
  const costs=[...table().querySelectorAll('tbody tr')].find(x=>x.textContent?.includes('Точная стоимость'))!;
  expect([...costs.querySelectorAll('summary')].map(x=>x.textContent)).toEqual(['7','12']);
  await click('Назначение · Пример');
  expect(host.querySelector('dialog')?.textContent).toContain('Запад');
  expect(vi.mocked(api).mock.calls.some(([r])=>r.includes('/other/revisions/second/price/1?day='+day)&&r.includes('area=0'))).toBe(true);
  await act(async()=>{host.querySelector('dialog')!.dispatchEvent(new Event('close'))});
  expect(select.value).toBe('0');
  expect(host.querySelector('dialog')).toBeNull();
  expect(host.querySelector('.rc-drill')?.textContent).toContain('Запад');
});
