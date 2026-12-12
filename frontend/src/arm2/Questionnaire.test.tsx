import {FilePreview} from './FilePreview';
// @vitest-environment jsdom
import {act} from 'react';
import {createRoot} from 'react-dom/client';
import {MemoryRouter} from 'react-router-dom';
import {afterEach, beforeEach, expect, it, vi} from 'vitest';
import {api, ApiError} from '../api';
import type {QuestionnaireDraft, QuestionnaireOperation, QuestionnaireReceipt} from './api';
import * as questionnaireTransport from './api';
import Questionnaire, {QuestionnaireExport} from './Questionnaire';
import {errorText} from './model';
import {readFileSync} from 'node:fs';
import {getDocument, GlobalWorkerOptions} from 'pdfjs-dist';

vi.mock('pdfjs-dist',()=>({getDocument:vi.fn(),GlobalWorkerOptions:{workerSrc:''}}));

vi.mock('../api',async original=>({...await original<typeof import('../api')>(),api:vi.fn()}));
let host:HTMLDivElement,root:ReturnType<typeof createRoot>,draft:QuestionnaireDraft,receipt:QuestionnaireReceipt;
let lost=false,applied=false,stale=false;
let job:QuestionnaireOperation|null;
const clone=<T,>(value:T):T=>structuredClone(value);
const tick=()=>new Promise(resolve=>setTimeout(resolve,5));
function operation(body:unknown,state:QuestionnaireOperation['state'],extra:Partial<QuestionnaireOperation>={}) {
  const request=body as {command_id:string;revision:number;without_documents?:boolean};
  return {id:request.command_id,draft_id:draft.id,filename:draft.filename!,revision:request.revision,
    updated_at:receipt.accepted_at,without_documents:!!request.without_documents,state,progress:{phase:'SAVING'},...extra} satisfies QuestionnaireOperation;
}
beforeEach(()=>{
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?:boolean}).IS_REACT_ACT_ENVIRONMENT=true;
  host=document.createElement('div');document.body.append(host);root=createRoot(host);
  lost=applied=stale=false;job=null;
  draft={id:'00000000-0000-4000-8000-000000000005',revision:1,status:'OPEN',filename:'synthetic.xlsx',preview_id:'a'.repeat(64),choices:{cp_fields:[]},comparison:{
    cp:{key:'CP',id:null,target:null,version:null,hint:'Hint only',error:'Choose CP',candidates:[{id:'CP-000001',name:'Synthetic CP',inn:null}],fields:{phone:{current:'old',proposed:'new',selected:false,equal:false,error:null},name:{current:'Same',proposed:'Same',selected:false,equal:true,error:null}}},
    representatives:[],vehicles:[],documents:[],types:[],document_kinds:[],warnings:[],filled_date:'2026-10-21',uploaded_at:'2026-11-18T08:00:00+00:00'}};
  receipt={command_id:'',draft_id:draft.id,cp_id:'CP-000001',filled_date:'2026-10-21',uploaded_at:'2026-11-18T08:00:00+00:00',accepted_at:'2026-11-18T09:00:00+00:00',correlation_id:'correlation',no_op:false,event_ids:[17],objects:[{kind:'CP',id:'CP-000001',version:2}]};
  vi.mocked(api).mockReset();vi.mocked(api).mockImplementation(async(path,method='GET',body)=>{
    if(path==='/arm2/questionnaires'&&method==='GET')return [{id:draft.id,filename:draft.filename,revision:draft.revision,uploaded_at:draft.comparison?.uploaded_at}];
    if(path==='/arm2/questionnaires/receipts')return applied?[clone(receipt)]:[];
    if(path==='/arm2/questionnaires/operations')return job?[clone(job)]:[];
    if(path.endsWith('/operation')&&method==='GET')return clone(job);
    if(path.startsWith('/arm2/questionnaires?')&&method==='POST')return clone(draft);
    if(path==='/arm2/questionnaires/'+draft.id&&method==='GET')return applied?{...clone(draft),status:'ACCEPTED',receipt:clone(receipt)}:clone(draft);
    if(path==='/arm2/questionnaires/'+draft.id&&method==='PUT'){
      draft.choices=(body as {choices:QuestionnaireDraft['choices']}).choices;
      draft.revision++;
      draft.comparison!.cp.target=draft.choices?.cp_target||null;
      draft.comparison!.cp.id=draft.choices?.cp_target==='CP-000001'?'CP-000001':null;
      draft.comparison!.cp.error=draft.choices?.cp_target?null:'Choose CP';
      for(const [field,value] of Object.entries(draft.comparison!.cp.fields)){
        value.selected=!!draft.choices?.cp_fields?.includes(field);
        const edit=draft.choices?.cp_edits?.[field];
        if(edit!==undefined){value.proposed=edit;value.error=null;}
      }
      for(const value of draft.comparison!.representatives){
        const choice=draft.choices?.representatives?.[value.key];value.sources=choice?.sources||{};value.target=choice?.target||null;
        for(const [field,f] of Object.entries(value.fields)){
          f.selected=!!choice?.fields?.includes(field);
          const source=choice?.sources?.[field],alternatives=value.conflicts?.[field];
          if(alternatives&&source){f.proposed=alternatives[source];f.error=null;f.equal=f.proposed===f.current;}
        }
      }
      return clone(draft);
    }
    if(path.endsWith('/operation')&&method==='POST'){
      if(stale)throw new ApiError(409,'Сверка устарела');
      receipt.command_id=(body as {command_id:string}).command_id;
      applied=true;
      job=operation(body,'SUCCEEDED',{receipt:clone(receipt)});
      if(lost){lost=false;throw new Error('Connection lost after commit');}
      return clone(job);
    }
    if(method==='DELETE')return {status:'CANCELLED'};
    if(path==='/arm2/counterparties/CP-000001')return {id:'CP-000001',name:'Synthetic CP'};
    throw new Error('Unexpected '+method+' '+path);
  });
});
afterEach(async()=>{await act(async()=>root.unmount());host.remove();vi.restoreAllMocks();});
async function mount(path='/arm2/questionnaires',child?:React.ReactNode){await act(async()=>{root.render(<MemoryRouter initialEntries={[path]}>{child||<Questionnaire can={()=>true}/>}</MemoryRouter>);await tick();});}
async function click(text:string){await act(async()=>{const button=[...host.querySelectorAll<HTMLButtonElement>('button')].find(b=>b.textContent===text);if(!button)throw new Error('Missing '+text);button.click();await tick();});}
async function selectCP(){await act(async()=>{const select=host.querySelector<HTMLSelectElement>('select[aria-label="Решение о контрагенте"]')!;select.value='CP-000001';select.dispatchEvent(new Event('change',{bubbles:true}));await tick();});}
async function acceptPhone(){await act(async()=>{const control=host.querySelector<HTMLSelectElement>('select[aria-label="Решение Официальный телефон"]')!;control.value='set';control.dispatchEvent(new Event('change',{bubbles:true}));await tick();});}

it('edits an invalid BIK as text and only accepts the saved draft revision', async()=>{
  draft.comparison!.cp.fields.bik={current:null,proposed:'47102651',selected:false,equal:false,error:'Ожидается 9 цифр'};
  await mount('/arm2/questionnaires?draft='+draft.id);await selectCP();
  const decision=host.querySelector<HTMLSelectElement>('select[aria-label="Решение БИК"]')!;
  expect(decision.querySelector<HTMLOptionElement>('option[value=set]')!.disabled).toBe(true);
  await act(async()=>{decision.value='edit';decision.dispatchEvent(new Event('change',{bubbles:true}));await tick();});
  expect([...host.querySelectorAll('button')].find(b=>b.textContent==='Принять изменения')!.disabled).toBe(true);
  const input=host.querySelector<HTMLInputElement>('input[aria-label="Исправить БИК"]')!;
  await act(async()=>{Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value')!.set!.call(input,'012345678');
    input.dispatchEvent(new Event('input',{bubbles:true}));await tick();});
  await click('Сохранить правку');
  expect(draft.choices?.cp_edits).toEqual({bik:'012345678'});
  expect(draft.choices?.cp_fields).toContain('bik');
  await click('Принять изменения');
  expect(vi.mocked(api).mock.calls.find(([path,method])=>path.endsWith('/operation')&&method==='POST')?.[2]).toMatchObject({revision:draft.revision});
});

it('CSP permits only same-origin/blob PDF workers; renderer errors retain the original download',async()=>{
  const nginx=readFileSync('nginx.conf','utf8');
  expect(nginx).toContain("worker-src 'self' blob:");
  expect(nginx).toMatch(/location \/assets\/\s*\{[^}]*location ~ \\\.mjs\$\s*\{\s*types\s*\{\s*application\/javascript mjs;/s);
  vi.stubGlobal('fetch',vi.fn().mockResolvedValue({arrayBuffer:async()=>new ArrayBuffer(8)}));
  vi.mocked(getDocument).mockImplementation(()=>({promise:Promise.reject(new Error('renderer failed')),destroy:vi.fn()}) as never);
  await act(async()=>{root.render(<FilePreview value={{url:'blob:verified',name:'synthetic.pdf',media:'application/pdf',blob:{arrayBuffer:async()=>new ArrayBuffer(8)} as Blob}} close={()=>{}}/>);await tick();});
  expect(GlobalWorkerOptions.workerSrc).toContain('pdf.worker');
  expect(new URL(GlobalWorkerOptions.workerSrc).searchParams.get('module')).toBe('1');
  expect(fetch).not.toHaveBeenCalled(); // Reuse the verified Blob; connect-src need not allow blob fetch.
  expect(host.textContent).toContain('Не удалось отобразить PDF во встроенном просмотре');
  expect(host.textContent).not.toContain('Не удалось связаться с сервером');
  expect(host.querySelector('a[download="synthetic.pdf"]')?.getAttribute('href')).toBe('blob:verified');
  vi.unstubAllGlobals();
});

it('PDF rendering uses verified bytes and opaque files offer download without inline rendering',async()=>{
  vi.stubGlobal('fetch',vi.fn().mockResolvedValue({arrayBuffer:async()=>new ArrayBuffer(8)}));
  const render=vi.fn().mockReturnValue({promise:Promise.resolve(),cancel:vi.fn()});
  const getPage=vi.fn(async()=>({getViewport:()=>({width:100,height:100}),render}));
  vi.mocked(getDocument).mockReturnValue({promise:Promise.resolve({numPages:2,getPage}),destroy:vi.fn()} as never);
  await act(async()=>{root.render(<FilePreview value={{url:'blob:verified',name:'synthetic.pdf',media:'application/pdf',blob:{arrayBuffer:async()=>new ArrayBuffer(8)} as Blob}} close={()=>{}}/>);await tick();});
  await act(async()=>{await tick();});
  expect(render).toHaveBeenCalledWith(expect.objectContaining({annotationMode:0}));
  await act(async()=>{[...host.querySelectorAll('button')].find(b=>b.textContent==='Следующая страница')!.click();await tick();});
  expect(getPage).toHaveBeenLastCalledWith(2);
  expect(host.querySelector('nav')?.textContent).toContain('2 / 2');
  expect(fetch).not.toHaveBeenCalled();
  expect(host.querySelector('[role="alert"]')).toBeNull();
  await act(async()=>{root.render(<FilePreview key="opaque" value={{url:'blob:opaque',name:'qqq.doc',media:'application/octet-stream',blob:new Blob(['opaque'])}} close={()=>{}}/>);await tick();});
  expect(host.textContent).toContain('Формат доступен скачиванием оригинала');
  expect(host.querySelector('canvas,iframe,object')).toBeNull();
  vi.unstubAllGlobals();
});

it('opens an independent same-origin preview page without fetching or rendering in the questionnaire',async()=>{
  draft.comparison!.documents=[{key:'file',name:'synthetic.doc',parent_key:'CP',role:'Card',upload_id:'upload',selected:false,media_type:'application/octet-stream'}];
  const tab={opener:window} as unknown as Window;
  const open=vi.spyOn(window,'open').mockReturnValue(tab);
  const bytes=vi.spyOn(questionnaireTransport,'previewBytes');
  await mount('/arm2/questionnaires?draft='+draft.id);
  await click('Просмотр');
  expect(open).toHaveBeenCalledOnce();
  const [url,target]=open.mock.calls[0];
  const parsed=new URL(String(url),window.location.href);
  expect(parsed.pathname).toBe('/questionnaire-preview.html');expect(target).toBe('_blank');
  const parameters=new URLSearchParams(parsed.hash.slice(1));
  expect(parameters.get('path')).toBe(`/arm2/questionnaires/${draft.id}/files/upload/preview`);
  expect(parameters.get('name')).toBe('synthetic.doc');
  expect(bytes).not.toHaveBeenCalled();expect(tab.opener).toBeNull();
  expect(host.querySelector('canvas,iframe,object')).toBeNull();
});

it('reports a blocked preview tab without fetching the file',async()=>{
  draft.comparison!.documents=[{key:'file',name:'synthetic.pdf',parent_key:'CP',role:'Card',upload_id:'upload',selected:false,media_type:'application/pdf'}];
  vi.spyOn(window,'open').mockReturnValue(null);
  const bytes=vi.spyOn(questionnaireTransport,'previewBytes');
  await mount('/arm2/questionnaires?draft='+draft.id);await click('Просмотр');
  expect(bytes).not.toHaveBeenCalled();
  expect(host.textContent).toContain('Разрешите открытие новой вкладки');
});

it('409 preserves safe backend detail while unknown client errors are not called network failures',()=>{
  expect(errorText(new ApiError(409,'Отдельно подтвердите конфликт личности, изменение типа или ОПФ'))).toContain('Отдельно подтвердите');
  expect(errorText(new ApiError(409,'<html>private</html>'))).not.toContain('<html>');
  expect(errorText(new Error('renderer failed'))).toBe('Не удалось выполнить операцию');
  expect(errorText(new TypeError('Failed to fetch'))).toContain('Не удалось связаться с сервером');
});

it('physical-file selector shows the resolved file rather than an obsolete manual workaround',async()=>{
  draft.choices!.documents={calibration:{upload_id:'old-sts',accept:false}};
  draft.comparison!.documents=[{key:'calibration',name:'calibration.pdf',parent_key:'CP',role:'Тарировка',
    upload_id:'resolved-calibration',selected:false,error:'Choose kind',attachment_options:[
      {id:'old-sts',name:'sts.pdf'},{id:'resolved-calibration',name:'calibration.pdf'}]}];
  await mount('/arm2/questionnaires?draft='+draft.id);
  expect(host.querySelector<HTMLSelectElement>('select[aria-label="Физический файл Тарировка"]')!.value).toBe('resolved-calibration');
  expect(vi.mocked(api).mock.calls.some(([,method])=>method==='PUT'||method==='POST')).toBe(false);
});

it('new package groups documents with each vehicle, keeps decisions and warns if every vehicle is excluded',async()=>{
  const fields={name:{current:null,proposed:'Truck',selected:true,equal:false,error:null},owner:{current:null,proposed:['CP','$CP'],proposed_display:'Synthetic CP',selected:true,equal:false,error:null}};
  draft.choices={cp_target:'new',vehicles:{'v:5':{include:true,fields:['name','owner']},'v:6':{include:true,fields:['name','owner']}},documents:{a:{accept:true},b:{accept:true}}};
  draft.comparison!.vehicles=[5,6].map(n=>({key:'v:'+n,row:n,id:null,plate_number:n===5?'А234ВС86':'1234АВ86',version:null,fields,errors:[],withdrawal:false,confirm_owner:false,without_type:false,source:'',volume_proposal:'',volume_notice:''}));
  draft.comparison!.documents=[5,6].map((n,i)=>({key:i?'b':'a',name:i?'abc.pdf':'qqq.doc',parent_key:'v:'+n,role:'СТС',upload_id:'upload'+n,selected:true,media_type:'application/pdf'}));
  await mount('/arm2/questionnaires?draft='+draft.id);
  const row5=host.querySelector('[aria-label="Строка техники 5"]')!;
  expect(row5.textContent).toContain('qqq.doc');expect(row5.textContent).not.toContain('abc.pdf');
  expect(host.querySelector('[aria-label="Будет принято"]')!.textContent).toContain('Машины: 2 из 2');
  expect(row5.textContent).not.toContain('$CP');
  for(const n of [5,6])await act(async()=>{const select=host.querySelector<HTMLSelectElement>(`select[aria-label="Добавить машину строка ${n}"]`)!;select.value='skip';select.dispatchEvent(new Event('change',{bubbles:true}));await tick();});
  expect(host.textContent).toContain('Машины не будут сохранены: 0 из 2');
  expect(draft.choices?.vehicles?.['v:5'].include).toBe(false);
});

it('CP clear is an explicit draft action, mutually exclusive with set, and identity needs its own approval',async()=>{
  draft.comparison!.cp.identity_conflict=true;
  draft.comparison!.cp.fields.legal_form={current:'ИП',proposed:'ИП',equal:true,selected:false,error:null,clear_candidate:true};
  await mount('/arm2/questionnaires?draft='+draft.id);await selectCP();
  expect(draft.choices?.confirm_identity).not.toBe(true);
  await act(async()=>{const control=host.querySelector<HTMLSelectElement>('select[aria-label="Решение Организационно-правовая форма"]')!;control.value='clear';control.dispatchEvent(new Event('change',{bubbles:true}));await tick();});
  expect(draft.choices?.cp_clears).toEqual(['legal_form']);
  expect(draft.choices?.cp_fields).not.toContain('legal_form');
  expect(vi.mocked(api).mock.calls.some(([p,method])=>p.endsWith('/operation')&&method==='POST')).toBe(false);
  await act(async()=>{[...host.querySelectorAll('label')].find(l=>l.textContent?.startsWith('Подтверждаю использование выбранного контрагента'))!.querySelector<HTMLInputElement>('input')!.click();await tick();});
  expect(draft.choices?.confirm_identity).toBe(true);
  await click('Отклонить загрузку целиком');
  expect(vi.mocked(api).mock.calls.some(([p,method])=>p.endsWith('/operation')&&method==='POST')).toBe(false);
});

it('receipt displays actual before/after fields and a direct card link',async()=>{
  receipt.changes=[{kind:'CP',id:'CP-000001',operation:'UPDATED',url:'/arm2/cp/CP-000001',fields:{phone:{before:'old phone',after:'new phone'}}}];
  await mount('/arm2/questionnaires?draft='+draft.id);await selectCP();await acceptPhone();await click('Принять изменения');
  const table=host.querySelector('[aria-label="Протокол приёмки анкеты"] table')!;
  expect(table.textContent).toContain('Официальный телефон');expect(table.textContent).toContain('old phone');expect(table.textContent).toContain('new phone');
  expect(table.querySelector('a')!.getAttribute('href')).toBe('/arm2/cp/CP-000001');
});

it('reopens historical questionnaire results without navigating to a deleted record',async()=>{
  applied=true;
  const current_object={state:'DELETED' as const,event_id:19};
  receipt.cp_id=null;
  receipt.cp_current_object=current_object;
  receipt.changes=[{kind:'CP',id:'CP-000001',operation:'UPDATED',current_object,
    fields:{phone:{before:'old phone',after:'accepted phone'}}}];
  await mount('/arm2/questionnaires?draft='+draft.id);
  expect(host.textContent).toContain('Объект удалён');
  expect(host.textContent).toContain('accepted phone');
  expect(host.querySelector('a[href="/arm2/cp/CP-000001"]')).toBeNull();
});

it('V3 signer conflict needs an explicit source and a separate field approval; no access controls',async()=>{
  draft.comparison!.representatives=[{key:'0',id:'CPREP-000001',target:'CPREP-000001',version:1,error:null,signer:false,
    source_id:'CPREP-000001',source_comment:'Synthetic review note',signer_hint:true,conflicts:{name:{passport:'Passport name',list:'List name'}},sources:{},
    fields:{name:{current:'Current name',proposed:'List name',selected:false,equal:false,error:'Choose source'}},
    candidates:[{id:'CPREP-000001',name:'Current name'}]}];
  draft.choices!.representatives={'0':{target:'CPREP-000001',fields:[]}};
  await mount('/arm2/questionnaires?draft='+draft.id);
  expect(host.textContent).toContain('Паспорт: Passport name');
  expect(host.textContent).toContain('Представители: List name');
  expect(host.textContent).toContain('Пометка анкеты: Synthetic review note');
  expect(host.querySelector<HTMLOptionElement>('select[aria-label="Решение Рабочее имя"] option[value=set]')!.disabled).toBe(true);
  await act(async()=>{const select=host.querySelector<HTMLSelectElement>('select[aria-label="Источник подписанта Рабочее имя"]')!;select.value='passport';select.dispatchEvent(new Event('change',{bubbles:true}));await tick();});
  expect(draft.choices!.representatives!['0'].sources).toEqual({name:'passport'});
  expect(draft.choices!.representatives!['0'].fields).toEqual([]);
  await act(async()=>{const select=host.querySelector<HTMLSelectElement>('select[aria-label="Решение Рабочее имя"]')!;select.value='set';select.dispatchEvent(new Event('change',{bubbles:true}));await tick();});
  expect(draft.choices!.representatives!['0'].fields).toEqual(['name']);
  expect(vi.mocked(api).mock.calls.some(([path,method])=>path.endsWith('/operation')&&method==='POST')).toBe(false);
  expect(host.querySelector('input[name="user_id"]')).toBeNull();
});

it('T01 opens comparison on file selection with no second upload confirmation and no domain save',async()=>{
  await mount();
  await act(async()=>{const input=host.querySelector<HTMLInputElement>('input[type=file]')!;Object.defineProperty(input,'files',{configurable:true,value:[new File(['synthetic'],'synthetic.xlsx')]});input.dispatchEvent(new Event('change',{bubbles:true}));await tick();});
  expect(host.textContent).toContain('Черновик сохранён на сервере');
  expect(host.textContent).not.toContain('Hint only');
  expect(api).toHaveBeenCalledWith('/arm2/questionnaires?filename=synthetic.xlsx','POST',expect.any(File));
  expect(vi.mocked(api).mock.calls.some(([path, method])=>path==='/arm2/questionnaires/'+draft.id && method==='GET')).toBe(false);
  expect(vi.mocked(api).mock.calls.some(([p,method])=>p.endsWith('/operation')&&method==='POST')).toBe(false);
});

it('T03/T05 only explicitly selected unequal fields are persisted in the draft before atomic SAVE',async()=>{
  await mount('/arm2/questionnaires?draft='+draft.id);
  expect(host.querySelectorAll('tbody tr')).toHaveLength(1); // Equal values need no second approval.
  await selectCP();await acceptPhone();
  const edits=vi.mocked(api).mock.calls.filter(([,method])=>method==='PUT');
  expect((edits.at(-1)![2] as {choices:{cp_fields:string[]}}).choices.cp_fields).toEqual(['phone']);
  expect(applied).toBe(false);
  await click('Принять изменения');
  expect(host.textContent).toContain('Изменения приняты');
  expect(host.textContent).toContain('События истории: 17');
});

it.each([false,true])('storage failure offers an explicit separate data-only command; lost response=%s',async lostResponse=>{
  const original=vi.mocked(api).getMockImplementation()!;
  let saved:QuestionnaireReceipt|undefined,interrupted=false;
  const requests:{command_id:string;revision:number;preview_id?:string;without_documents?:boolean}[]=[];
  vi.mocked(api).mockImplementation(async(path,method='GET',body)=>{
    if(path.endsWith('/operation')&&method==='POST'){
      const request=body as typeof requests[number];requests.push(clone(request));
      if(!request.without_documents){job=operation(body,'FAILED',{failure:{code:'STORAGE',retryable:true,can_save_without_documents:true,message:'Яндекс.Диск не подтвердил сохранение'}});return job;}
      saved||={...clone(receipt),command_id:request.command_id,without_documents:true,documents_pending:true};
      job=operation(body,'SUCCEEDED',{receipt:clone(saved)});
      if(lostResponse&&!interrupted){interrupted=true;throw new TypeError('Failed to fetch');}
      return clone(job);
    }
    if(saved&&path==='/arm2/questionnaires/'+draft.id&&method==='GET')return {...clone(draft),revision:draft.revision+1,documents_pending:true,receipt:clone(saved)};
    return original(path,method,body);
  });
  await mount('/arm2/questionnaires?draft='+draft.id);await selectCP();await acceptPhone();
  await click('Принять изменения');
  expect(host.textContent).toContain('Яндекс.Диск не подтвердил сохранение');
  expect(host.querySelector<HTMLDialogElement>('dialog')?.open).toBe(true);
  expect(requests).toHaveLength(1);expect(requests[0].without_documents).toBeUndefined();
  await click('Сохранить выбранные данные без документов');
  if(lostResponse)await act(async()=>{await tick();});
  expect(requests[1].without_documents).toBe(true);
  expect(requests[1].command_id).not.toBe(requests[0].command_id);
  expect(requests).toHaveLength(2);
  expect(host.textContent).toContain('Данные сохранены без документов');
  expect(host.textContent).toContain('Для дозагрузки проверьте привязки');
  expect(host.querySelector('[aria-label="Сверка анкеты"]')).not.toBeNull();
});

it('leaves the storage failure dialog without saving or losing choices and unlocks review',async()=>{
  const original=vi.mocked(api).getMockImplementation()!;
  vi.mocked(api).mockImplementation(async(path,method='GET',body)=>{
    if(path.endsWith('/operation')&&method==='POST'){
      job=operation(body,'FAILED',{failure:{code:'STORAGE',retryable:true,can_save_without_documents:true,message:'Яндекс.Диск недоступен'}});
      return job;
    }
    return original(path,method,body);
  });
  await mount('/arm2/questionnaires?draft='+draft.id);await selectCP();await acceptPhone();
  await click('Принять изменения');
  expect(host.querySelector<HTMLDialogElement>('dialog')?.open).toBe(true);
  await click('Вернуться к сверке');
  expect(host.querySelector('dialog')).toBeNull();
  const save=[...host.querySelectorAll<HTMLButtonElement>('button')].find(b=>b.textContent==='Принять изменения')!;
  expect(save.disabled).toBe(false);expect(draft.choices?.cp_fields).toContain('phone');
  expect(vi.mocked(api).mock.calls.filter(([p,method])=>p.endsWith('/operation')&&method==='POST')).toHaveLength(1);
  await click('Принять изменения');
  const dialog=host.querySelector<HTMLDialogElement>('dialog')!;
  await act(async()=>{dialog.dispatchEvent(new Event('cancel',{cancelable:true}));await tick();});
  expect(host.querySelector('dialog')).toBeNull();expect(save.disabled).toBe(false);
});

it('T04 a lost start response recovers the saved result by reading status without another write',async()=>{
  await mount('/arm2/questionnaires?draft='+draft.id);await selectCP();await acceptPhone();lost=true;
  await click('Принять изменения');
  await act(async()=>{await tick();});
  const calls=vi.mocked(api).mock.calls.filter(([p,method])=>p.endsWith('/operation')&&method==='POST');
  expect(calls).toHaveLength(1);
  expect(calls.every(([p])=>p.startsWith('/arm2/questionnaires/'))).toBe(true);
  expect(host.textContent).toContain('Изменения приняты');
});

it('reopens a running acceptance and displays progress without registering a new job',async()=>{
  job=operation({command_id:'running',revision:draft.revision},'RUNNING',{progress:{phase:'TRANSFERRING',done:14,total:20}});
  await mount('/arm2/questionnaires?draft='+draft.id);
  expect(host.textContent).toContain('Подготовлено файлов: 14 из 20');
  expect(host.textContent).toContain('Можно перейти к другой работе');
  expect([...host.querySelectorAll('button')].find(b=>b.textContent==='Принять изменения')?.disabled).toBe(true);
  expect(vi.mocked(api).mock.calls.filter(([p,method])=>p.endsWith('/operation')&&method==='POST')).toHaveLength(0);
  job={...job,state:'SUCCEEDED',receipt:clone(receipt)};
  applied=true;
  await act(async()=>{await new Promise(resolve=>setTimeout(resolve,2100));});
  expect(host.querySelector('[aria-label="Протокол приёмки анкеты"]')).not.toBeNull();
});

it('polls a committed receipt until the worker publishes terminal success',async()=>{
  job=operation({command_id:'committed',revision:draft.revision},'RUNNING',{receipt:clone(receipt)});
  vi.useFakeTimers();
  try{
    await act(async()=>{root.render(<MemoryRouter initialEntries={['/arm2/questionnaires?draft='+draft.id]}>
      <Questionnaire can={()=>true}/>
    </MemoryRouter>);});
    const requests=(method:string)=>vi.mocked(api).mock.calls.filter(([path,verb])=>path.endsWith('/operation')&&verb===method);
    const before=requests('GET').length;
    await act(async()=>{await vi.advanceTimersByTimeAsync(2000);});
    expect(requests('GET').length).toBeGreaterThan(before);
    expect(host.textContent).toContain('Можно перейти к другой работе');
    expect(host.textContent).not.toContain('Изменения приняты');
    expect(host.querySelector('[aria-label="Протокол приёмки анкеты"]')).toBeNull();

    job={...job,state:'SUCCEEDED'};
    applied=true;
    await act(async()=>{await vi.advanceTimersByTimeAsync(2000);});
    expect(host.querySelector('[aria-label="Протокол приёмки анкеты"]')).not.toBeNull();
    expect(host.textContent).toContain('Изменения приняты');
    expect(requests('POST')).toHaveLength(0);
  }finally{
    vi.useRealTimers();
  }
});


it('T24 a 409 preserves the server draft and offers explicit reopen before changing decisions',async()=>{
  await mount('/arm2/questionnaires?draft='+draft.id);await selectCP();await acceptPhone();stale=true;
  await click('Принять изменения');
  expect(host.textContent).toContain('Сверка устарела');
  expect(host.querySelector<HTMLSelectElement>('select[aria-label="Решение Официальный телефон"]')!.disabled).toBe(true);
  await click('Повторно открыть сверку');
  expect(host.querySelector<HTMLSelectElement>('select[aria-label="Решение Официальный телефон"]')!.value).toBe('set');
  expect(host.querySelector<HTMLSelectElement>('select[aria-label="Решение Официальный телефон"]')!.disabled).toBe(false);
});

it('T23 cancelling the whole package clears the review without calling SAVE',async()=>{
  await mount('/arm2/questionnaires?draft='+draft.id);await click('Отклонить загрузку целиком');
  expect(api).toHaveBeenCalledWith('/arm2/questionnaires/'+draft.id,'DELETE');
  expect(host.querySelector('[aria-label="Сверка анкеты"]')).toBeNull();
  expect(vi.mocked(api).mock.calls.some(([p,method])=>p.endsWith('/operation')&&method==='POST')).toBe(false);
});

it('T25/T28 reopen shows separate completion/upload dates and accepted receipt date',async()=>{
  applied=true;
  await mount('/arm2/questionnaires?draft='+draft.id);
  expect(host.textContent).toContain('2026-10-21');expect(host.textContent).toContain('2026-11-18T08:00:00');expect(host.textContent).toContain('2026-11-18T09:00:00');
  expect(host.querySelector('[aria-label="Сверка анкеты"]')).toBeNull();
});

it('T27 incomplete ZIP is never downloaded silently and requires a typed reason',async()=>{
  let respond:(value:unknown)=>void=()=>{};
  vi.mocked(api).mockImplementation(async(_p,_m,body)=>{
    if((body as {incomplete_reason?:string}).incomplete_reason)return {data:'eA==',filename:'questionnaire.zip',media_type:'application/zip'};
    return await new Promise(resolve=>{respond=resolve;});
  });
  vi.stubGlobal('URL',Object.assign(URL,{createObjectURL:vi.fn(()=> 'blob:synthetic'),revokeObjectURL:vi.fn()}));
  vi.spyOn(HTMLAnchorElement.prototype,'click').mockImplementation(()=>{});
  await mount('/',<QuestionnaireExport cpId="CP-000001"/>);await click('Выгрузить ZIP с текущими документами');
  expect(host.querySelector('[role=status]')?.textContent).toContain('Собираем ZIP');
  await act(async()=>{respond({confirmation_required:true,missing:[{name:'missing.pdf',file_id:'FILE-000001',document_id:'DOCUMENT-000001'}]});await tick();});
  expect(host.textContent).toContain('missing.pdf');
  const button=[...host.querySelectorAll<HTMLButtonElement>('button')].find(b=>b.textContent==='Явно выдать неполный ZIP')!;
  expect(button.disabled).toBe(true);
  await act(async()=>{const input=host.querySelector('input')!;Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value')!.set!.call(input,'Acknowledged by operator');input.dispatchEvent(new Event('input',{bubbles:true}));await tick();});
  await click('Явно выдать неполный ZIP');
  expect(vi.mocked(api).mock.calls.at(-1)![2]).toEqual({format:'zip',incomplete_reason:'Acknowledged by operator'});
  expect(host.querySelector('[role=status]')?.textContent).toContain('ZIP подготовлен');
});
