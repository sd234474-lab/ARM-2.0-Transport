import type {EventSummary} from './api';

export const foundationHistory = (type?: string) => type === 'WORK' || type === 'CONTRACT' || !!type?.startsWith('CONTRACT-');
const operations: Record<string, string> = {
  CREATED: 'Создание', UPDATED: 'Изменение', MARKED: 'Пометка на удаление', UNMARKED: 'Снятие пометки', DELETED: 'Удаление',
};
export const eventCaption = (event: EventSummary) => foundationHistory(event.object_type)
  ? operations[event.operation] ?? 'Операция' : event.operation;
export const eventSource = (event: EventSummary) => {
  if (!foundationHistory(event.object_type)) return event.source;
  if (event.source === 'arm2-contract-approval') return 'Утверждение редакции';
  if (event.source === 'arm2-contract-import') return 'Первичное наполнение';
  if (event.source === 'arm2-api-deletion') return 'Удаление объектов';
  return 'Карточка справочника';
};
export const eventActor = (event: EventSummary) => foundationHistory(event.object_type)
  ? event.actor_kind === 'HUMAN' ? 'Оператор' : 'Система' : event.actor_kind + ' ' + event.actor_id;
export const contractFields: Record<string, string> = {
  version: 'Версия записи', name: 'Наименование', short_name: 'Краткое наименование', kind: 'Тип договора',
  number: 'Номер', subject: 'Предмет договора', note: 'Примечание', description: 'Описание',
  parent_id: 'Родительский вид работ', unit_id: 'Единица измерения', metka_work_type_id: 'Вид работ в Метке',
  customer_cp_id: 'Заказчик', customer_org_id: 'Заказчик', contractor_cp_id: 'Исполнитель', contractor_org_id: 'Исполнитель',
  signed_on: 'Дата подписания', document_date: 'Дата документа', service_from: 'Начало работ', service_to: 'Окончание работ',
  term_end: 'Срок действия', ikz: 'ИКЗ', eis_url: 'Ссылка на ЕИС', archive_state: 'Состояние', state: 'Состояние редакции',
  revision_epoch: 'Изменение состава договора', predecessor_id: 'Предыдущая редакция', basis_kind: 'Вид основания',
  basis_document_id: 'Документ-основание', basis_document_revision_id: 'Комплект оригиналов',
  effective_from: 'Дата применимости', signed_amount: 'Подписанная сумма', approved_at: 'Время утверждения',
  contract_id: 'Договор', stage_id: 'Этап', territory_id: 'Территория', source_name: 'Название в договоре',
  source_locator: 'Источник', appendix_no: 'Приложение', position: 'Номер позиции',
  authored_conditions: 'Условия редакции', supersedes_id: 'Предыдущее условие', valid_from: 'Начало периода',
  valid_to: 'Конец периода', op_id: 'Физический показатель', area_id: 'Договорная территория', value: 'Объём работ',
  printed_total: 'Итог из документа', revision_id: 'Редакция', status: 'Состояние', basis_ids: 'Основания распределения',
  source_mk_rc_id: 'Исходная расчётная строка', sub_rc_id: 'Строка субподряда', version_id: 'Версия распределения',
  cell_id: 'Клетка', numerator: 'Числитель', denominator: 'Знаменатель', volume: 'Объём', notes: 'Обоснование',
  method: 'Метод', certainty: 'Подтверждённость', coverage: 'Охват', deletion_mark: 'Пометка на удаление',
};
const values: Record<string, string> = {
  MK: 'Муниципальный контракт', SUB: 'Субподряд', ACTIVE: 'Действует', ARCHIVED: 'В архиве', DRAFT: 'Черновик',
  APPROVED: 'Утверждена', HISTORICAL: 'Историческая', ORIGINAL: 'Договор', AMENDMENT: 'Дополнительное соглашение',
  MISSING: 'Нет значения', EXPLICIT_ZERO: 'Подтверждённый ноль', VALUE: 'Указано',
  EVEN: 'Поровну', SHARES: 'По долям', PHYSICAL: 'По физическому объёму', CONDITIONAL: 'Условное',
  REFINED: 'Уточнённое', PASSPORT: 'По паспорту', COMPLETE: 'Полный', INCOMPLETE: 'Неполный',
};
export function contractValue(field: string, value: unknown) {
  if (value === null || value === undefined || value === '') return '—';
  if (field.endsWith('_id')) return 'Связь установлена';
  if (Array.isArray(value)) return value.length + ' записей';
  if (value === true) return 'Да';
  if (value === false) return 'Нет';
  if (['kind', 'archive_state', 'state', 'basis_kind', 'status', 'method', 'certainty', 'coverage'].includes(field)) {
    return values[String(value)] ?? 'Неизвестное состояние';
  }
  return typeof value === 'string' || typeof value === 'number' ? String(value) : 'Сведения недоступны';
}
