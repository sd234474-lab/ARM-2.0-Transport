"""Function permissions, shared defaults and prerequisites for operator accounts."""

from enum import StrEnum


class Permission(StrEnum):
    REPORTS_VIEW = "reports_view"
    PHOTOS_VIEW = "photos_view"
    PHOTOS_SORT = "photos_sort"
    ORIGINALS_VIEW = "originals_view"
    PHOTOS_EDIT = "photos_edit"
    SPAM_VIEW = "spam_view"
    REPORTS_EXPORT = "reports_export"
    PREVIEWS_REMOVE = "previews_remove"
    DISTRICTS_VIEW = "districts_view"
    DISTRICTS_EDIT = "districts_edit"
    CHATS_MANAGE = "chats_manage"
    AUDIT_VIEW = "audit_view"
    JOBS_MANAGE = "jobs_manage"
    EXCHANGE_MANAGE = "exchange_manage"
    LEARNING_MANAGE = "learning_manage"
    NEWS_VIEW = "news_view"
    DAYS_REVIEW = "days_review"
    DAILY_REPORTS_VIEW = "daily_reports_view"
    DAILY_REPORTS_EDIT = "daily_reports_edit"
    DAILY_REPORTS_CONFIGURE = "daily_reports_configure"
    ARM2_TYPE_VIEW = "arm2_type_view"
    ARM2_TYPE_EDIT = "arm2_type_edit"
    ARM2_VEH_VIEW = "arm2_veh_view"
    ARM2_VEH_EDIT = "arm2_veh_edit"
    ARM2_CP_VIEW = "arm2_cp_view"
    ARM2_CP_EDIT = "arm2_cp_edit"
    ARM2_ORG_VIEW = "arm2_org_view"
    ARM2_ORG_EDIT = "arm2_org_edit"
    ARM2_DOC_KIND_VIEW = "arm2_doc_kind_view"
    ARM2_DOC_KIND_EDIT = "arm2_doc_kind_edit"
    ARM2_UNIT_VIEW = "arm2_unit_view"
    ARM2_UNIT_EDIT = "arm2_unit_edit"
    ARM2_TERR_VIEW = "arm2_terr_view"
    ARM2_TERR_EDIT = "arm2_terr_edit"
    ARM2_TERR_IMPORT = "arm2_terr_import"
    ARM2_WORK_VIEW = "arm2_work_view"
    ARM2_WORK_EDIT = "arm2_work_edit"
    ARM2_CONTRACT_VIEW = "arm2_contract_view"
    ARM2_CONTRACT_EDIT = "arm2_contract_edit"
    ARM2_CONTRACT_APPROVE = "arm2_contract_approve"
    ARM2_DOCUMENT_VIEW = "arm2_document_view"
    ARM2_DOCUMENT_EDIT = "arm2_document_edit"
    ARM2_DELETE_MARK = "arm2_delete_mark"
    ARM2_DELETE_EXECUTE = "arm2_delete_execute"


PERMISSIONS = {
    Permission.ARM2_WORK_VIEW: ("Просмотр видов работ АРМ 2.0", "АРМ 2.0", ()),
    Permission.ARM2_WORK_EDIT: ("Редактирование видов работ АРМ 2.0", "АРМ 2.0", (Permission.ARM2_WORK_VIEW,)),
    Permission.ARM2_CONTRACT_VIEW: ("Просмотр договоров АРМ 2.0", "АРМ 2.0", ()),
    Permission.ARM2_CONTRACT_EDIT: ("Редактирование договоров АРМ 2.0", "АРМ 2.0", (Permission.ARM2_CONTRACT_VIEW,)),
    Permission.ARM2_CONTRACT_APPROVE: (
        "Утверждение редакций договоров АРМ 2.0", "АРМ 2.0",
        (Permission.ARM2_CONTRACT_VIEW, Permission.ARM2_CONTRACT_EDIT),
    ),
    Permission.ARM2_TERR_VIEW: ("Просмотр территорий АРМ 2.0", "АРМ 2.0", ()),
    Permission.ARM2_TERR_EDIT: ("Редактирование территорий АРМ 2.0", "АРМ 2.0", (Permission.ARM2_TERR_VIEW,)),
    Permission.ARM2_TERR_IMPORT: (
        "Импорт территорий АРМ 2.0", "АРМ 2.0", (Permission.ARM2_TERR_VIEW, Permission.ARM2_TERR_EDIT),
    ),
    Permission.ARM2_DELETE_MARK: ("Пометка объектов на удаление", "АРМ 2.0", ()),
    Permission.ARM2_DELETE_EXECUTE: ("Удаление помеченных объектов", "АРМ 2.0", (Permission.ARM2_DELETE_MARK,)),
    Permission.ARM2_DOCUMENT_VIEW: ("Просмотр документов ARM 2.0", "АРМ 2.0", ()),
    Permission.ARM2_DOCUMENT_EDIT: ("Редактирование документов ARM 2.0", "АРМ 2.0", (Permission.ARM2_DOCUMENT_VIEW,)),
    Permission.ARM2_UNIT_VIEW: ("Просмотр единиц измерения АРМ 2.0", "АРМ 2.0", ()),
    Permission.ARM2_UNIT_EDIT: (
        "Редактирование единиц измерения АРМ 2.0", "АРМ 2.0", (Permission.ARM2_UNIT_VIEW,),
    ),
    Permission.ARM2_DOC_KIND_VIEW: ("Просмотр типов документов ARM 2.0", "АРМ 2.0", ()),
    Permission.ARM2_DOC_KIND_EDIT: (
        "Редактирование типов документов ARM 2.0", "АРМ 2.0", (Permission.ARM2_DOC_KIND_VIEW,),
    ),
    Permission.ARM2_CP_VIEW: ("Просмотр контрагентов ARM 2.0", "АРМ 2.0", ()),
    Permission.ARM2_CP_EDIT: (
        "Редактирование контрагентов ARM 2.0", "АРМ 2.0", (Permission.ARM2_CP_VIEW,),
    ),
    Permission.ARM2_ORG_VIEW: ("Просмотр организаций ARM 2.0", "АРМ 2.0", ()),
    Permission.ARM2_ORG_EDIT: (
        "Редактирование организаций ARM 2.0", "АРМ 2.0", (Permission.ARM2_ORG_VIEW,),
    ),
    Permission.ARM2_TYPE_VIEW: (
        "Просмотр справочника типов техники",
        "АРМ 2.0",
        (),
    ),
    Permission.ARM2_TYPE_EDIT: (
        "Редактирование справочника типов техники",
        "АРМ 2.0",
        (Permission.ARM2_TYPE_VIEW,),
    ),
    Permission.ARM2_VEH_VIEW: (
        "Просмотр справочника техники",
        "АРМ 2.0",
        (),
    ),
    Permission.ARM2_VEH_EDIT: (
        "Редактирование справочника техники",
        "АРМ 2.0",
        (Permission.ARM2_VEH_VIEW,),
    ),
    Permission.DAILY_REPORTS_VIEW: ("Просмотр ежедневных отчётов по контрактам", "Отчётность по контрактам", ()),
    Permission.DAILY_REPORTS_EDIT: (
        "Составление и утверждение ежедневных отчётов", "Отчётность по контрактам", (Permission.DAILY_REPORTS_VIEW,),
    ),
    Permission.DAILY_REPORTS_CONFIGURE: (
        "Настройка реквизитов, контрактов и календаря работ", "Отчётность по контрактам", (Permission.DAILY_REPORTS_VIEW,),
    ),
    Permission.REPORTS_VIEW: ("Обзор и отчёты", "Фотографии и отчёты", ()),
    Permission.PHOTOS_VIEW: ("Просмотр фотографий", "Фотографии и отчёты", ()),
    Permission.PHOTOS_SORT: (
        "Изменение сортировки фотографий",
        "Фотографии и отчёты",
        (Permission.PHOTOS_VIEW,),
    ),
    Permission.ORIGINALS_VIEW: (
        "Открытие и скачивание оригиналов",
        "Фотографии и отчёты",
        (Permission.PHOTOS_VIEW,),
    ),
    Permission.PHOTOS_EDIT: (
        "Проверка, изменение и повторная обработка фото",
        "Фотографии и отчёты",
        (Permission.PHOTOS_VIEW,),
    ),
    Permission.DAYS_REVIEW: (
        "Проверка и закрытие дней",
        "Фотографии и отчёты",
        (Permission.PHOTOS_VIEW, Permission.PHOTOS_EDIT, Permission.REPORTS_VIEW),
    ),
    Permission.SPAM_VIEW: (
        "Просмотр раздела «Спам»",
        "Фотографии и отчёты",
        (Permission.PHOTOS_VIEW,),
    ),
    Permission.REPORTS_EXPORT: (
        "Скачивание Excel",
        "Фотографии и отчёты",
        (Permission.PHOTOS_VIEW, Permission.REPORTS_VIEW),
    ),
    Permission.PREVIEWS_REMOVE: (
        "Удаление превью без оригинала",
        "Фотографии и отчёты",
        (Permission.PHOTOS_VIEW,),
    ),
    Permission.DISTRICTS_VIEW: ("Просмотр карты микрорайонов", "Настройка сервиса", ()),
    Permission.DISTRICTS_EDIT: (
        "Изменение границ микрорайонов",
        "Настройка сервиса",
        (Permission.DISTRICTS_VIEW,),
    ),
    Permission.CHATS_MANAGE: ("Добавление и настройка чатов MAX", "Настройка сервиса", ()),
    Permission.AUDIT_VIEW: ("Журнал действий", "Настройка сервиса", ()),
    Permission.JOBS_MANAGE: ("Очередь обработки и повтор задач", "Настройка сервиса", ()),
    Permission.EXCHANGE_MANAGE: ("Фотоархив и структура папок", "Настройка сервиса", ()),
    Permission.LEARNING_MANAGE: ("Обучение нейросети", "Настройка сервиса", ()),
    Permission.NEWS_VIEW: ("Просмотр новостей", "Информация", ()),
}

# Preserve the capabilities of operators created before per-function access was introduced.
DEFAULT_OPERATOR_PERMISSIONS = [
    str(p)
    for p in (
        Permission.REPORTS_VIEW,
        Permission.PHOTOS_VIEW,
        Permission.ORIGINALS_VIEW,
        Permission.PHOTOS_EDIT,
        Permission.SPAM_VIEW,
        Permission.REPORTS_EXPORT,
        Permission.PREVIEWS_REMOVE,
        Permission.DISTRICTS_VIEW,
    )
]


def validate_permissions(values):
    selected = set(values)
    for code in selected:
        missing = set(PERMISSIONS[code][2]) - selected
        if missing:
            required = ", ".join(PERMISSIONS[p][0] for p in PERMISSIONS if p in missing)
            raise ValueError(f"«{PERMISSIONS[code][0]}» требует доступа: {required}")
    return [code for code in PERMISSIONS if code in selected]


def effective_permissions(user):
    if user.role == "ADMIN_OPERATOR":
        return [str(code) for code in PERMISSIONS]
    selected = set(user.permissions or []) & PERMISSIONS.keys()
    # Fail closed for a malformed stored set; normal writes are validated by the schemas.
    selected = {code for code in selected if set(PERMISSIONS[code][2]) <= selected}
    return [str(code) for code in PERMISSIONS if code in selected]


def has_permission(user, code):
    return code in effective_permissions(user)


def permission_catalog():
    return [
        {
            "code": str(code),
            "name": name,
            "group": group,
            "requires": list(requires),
            "default_operator": code in DEFAULT_OPERATOR_PERMISSIONS,
        }
        for code, (name, group, requires) in PERMISSIONS.items()
    ]


def job_permission(kind):
    if kind in {"PUBLISH", "EXCHANGE_GC", "ARCHIVE_ORGANIZE"}:
        return Permission.EXCHANGE_MANAGE
    if kind == "TRAIN":
        return Permission.LEARNING_MANAGE
    if kind == "REGEO":
        return Permission.DISTRICTS_EDIT
    if kind == "REMOVE_PREVIEW":
        return Permission.PREVIEWS_REMOVE
    if kind in {"BATCH", "SYNC", "REPLY"}:
        return Permission.PHOTOS_EDIT
    return None


def can_retry_job(user, kind):
    required = job_permission(kind)
    return user.role == "ADMIN_OPERATOR" or (required is not None and has_permission(user, required))
