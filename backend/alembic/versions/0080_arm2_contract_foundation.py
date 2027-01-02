"""Install work identities and the ARM2 contract schema."""

import sqlalchemy as sa

from alembic import op

revision = "0080"
down_revision = "0079"
branch_labels = None
depends_on = None

PREVIOUS_TYPES = (
    "TYPE", "VEH", "CP", "ORG", "CPREP", "ORGREP", "DOC-KIND", "DOCUMENT", "APPROVAL",
    "APPROVAL-ITEM", "UNIT", "UNIT-GRP", "TERR", "CELL",
)
NEW_TYPES = (
    "WORK", "CONTRACT", "CONTRACT-REV", "CONTRACT-STAGE", "CONTRACT-AREA", "CONTRACT-OP",
    "CONTRACT-OP-VALUE", "CONTRACT-RC", "CONTRACT-ALLOC", "CONTRACT-CELL-VER", "CONTRACT-CELL-ITEM",
)

TABLES = (
    "arm2_contracts",
    "arm2_contract_areas",
    "arm2_contract_ops",
    "arm2_contract_stages",
    "arm2_works",
    "arm2_contract_cell_versions",
    "arm2_contract_rcs",
    "arm2_contract_allocations",
    "arm2_contract_cell_items",
    "arm2_contract_revisions",
    "arm2_contract_allocation_terms",
    "arm2_contract_area_terms",
    "arm2_contract_op_values",
    "arm2_contract_rc_terms",
    "arm2_contract_stage_terms",
    "arm2_contract_cell_version_basis",
    "arm2_contract_rc_operands",
)

DDL = (
    """CREATE TABLE arm2_contracts (
    kind VARCHAR NOT NULL,
    number VARCHAR,
    name VARCHAR,
    subject VARCHAR,
    customer_cp_id VARCHAR,
    customer_org_id VARCHAR,
    contractor_cp_id VARCHAR,
    contractor_org_id VARCHAR,
    document_date DATE,
    signed_on DATE,
    service_from DATE,
    service_to DATE,
    term_end DATE,
    ikz VARCHAR,
    eis_url VARCHAR,
    archive_state VARCHAR NOT NULL,
    note VARCHAR,
    id VARCHAR NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_arm2_contract_identity CHECK (id ~ '^CONTRACT-[0-9]{6,}$' AND version > 0),
    CONSTRAINT ck_arm2_contract_parties CHECK ((kind='MK' AND customer_org_id IS NULL AND contractor_cp_id IS NULL) OR (kind='SUB' AND customer_cp_id IS NULL AND contractor_org_id IS NULL AND ikz IS NULL AND eis_url IS NULL)),
    CONSTRAINT ck_arm2_contract_service_period CHECK (service_to IS NULL OR service_from IS NULL OR service_to >= service_from),
    CONSTRAINT ck_arm2_contract_archive CHECK (archive_state IN ('ACTIVE','ARCHIVED')),
    FOREIGN KEY(customer_cp_id) REFERENCES arm2_counterparties (id),
    FOREIGN KEY(customer_org_id) REFERENCES arm2_organizations (id),
    FOREIGN KEY(contractor_cp_id) REFERENCES arm2_counterparties (id),
    FOREIGN KEY(contractor_org_id) REFERENCES arm2_organizations (id)
)""",
    """CREATE INDEX ix_arm2_contracts_contractor_cp_id ON arm2_contracts (contractor_cp_id)""",
    """CREATE INDEX ix_arm2_contracts_contractor_org_id ON arm2_contracts (contractor_org_id)""",
    """CREATE INDEX ix_arm2_contracts_customer_cp_id ON arm2_contracts (customer_cp_id)""",
    """CREATE INDEX ix_arm2_contracts_customer_org_id ON arm2_contracts (customer_org_id)""",
    """CREATE TABLE arm2_contract_areas (
    source_name VARCHAR NOT NULL,
    source_locator VARCHAR NOT NULL,
    territory_id VARCHAR NOT NULL,
    id VARCHAR NOT NULL,
    version INTEGER NOT NULL,
    contract_id VARCHAR NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_arm2_contract_area_identity CHECK (id ~ '^CONTRACT-AREA-[0-9]{6,}$' AND version > 0),
    UNIQUE (id, contract_id),
    FOREIGN KEY(territory_id) REFERENCES arm2_territories (id),
    FOREIGN KEY(contract_id) REFERENCES arm2_contracts (id)
)""",
    """CREATE INDEX ix_arm2_contract_areas_contract_id ON arm2_contract_areas (contract_id)""",
    """CREATE INDEX ix_arm2_contract_areas_territory_id ON arm2_contract_areas (territory_id)""",
    """CREATE TABLE arm2_contract_ops (
    name VARCHAR NOT NULL,
    appendix_no VARCHAR,
    unit_id VARCHAR NOT NULL,
    note VARCHAR,
    id VARCHAR NOT NULL,
    version INTEGER NOT NULL,
    contract_id VARCHAR NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_arm2_contract_op_identity CHECK (id ~ '^CONTRACT-OP-[0-9]{6,}$' AND version > 0),
    UNIQUE (id, contract_id),
    FOREIGN KEY(unit_id) REFERENCES arm2_units (id),
    FOREIGN KEY(contract_id) REFERENCES arm2_contracts (id)
)""",
    """CREATE INDEX ix_arm2_contract_ops_contract_id ON arm2_contract_ops (contract_id)""",
    """CREATE INDEX ix_arm2_contract_ops_unit_id ON arm2_contract_ops (unit_id)""",
    """CREATE TABLE arm2_contract_stages (
    number VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    id VARCHAR NOT NULL,
    version INTEGER NOT NULL,
    contract_id VARCHAR NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_arm2_contract_stage_identity CHECK (id ~ '^CONTRACT-STAGE-[0-9]{6,}$' AND version > 0),
    UNIQUE (id, contract_id),
    UNIQUE (contract_id, number),
    FOREIGN KEY(contract_id) REFERENCES arm2_contracts (id)
)""",
    """CREATE INDEX ix_arm2_contract_stages_contract_id ON arm2_contract_stages (contract_id)""",
    """CREATE TABLE arm2_works (
    id VARCHAR NOT NULL,
    name VARCHAR(500) NOT NULL,
    short_name VARCHAR(200),
    description VARCHAR,
    unit_id VARCHAR,
    parent_id VARCHAR,
    metka_work_type_id INTEGER,
    archive_state VARCHAR(12) NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_arm2_work_identity CHECK (id ~ '^WORK-[0-9]{6,}$' AND version > 0),
    CONSTRAINT ck_arm2_work_state CHECK (btrim(name) <> '' AND archive_state IN ('ACTIVE','ARCHIVED')),
    CONSTRAINT ck_arm2_work_not_own_parent CHECK (parent_id IS DISTINCT FROM id),
    FOREIGN KEY(unit_id) REFERENCES arm2_units (id),
    FOREIGN KEY(parent_id) REFERENCES arm2_works (id) DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY(metka_work_type_id) REFERENCES work_types (id)
)""",
    """CREATE INDEX ix_arm2_works_metka_work_type_id ON arm2_works (metka_work_type_id)""",
    """CREATE INDEX ix_arm2_works_parent_id ON arm2_works (parent_id)""",
    """CREATE INDEX ix_arm2_works_unit_id ON arm2_works (unit_id)""",
    """CREATE TABLE arm2_contract_cell_versions (
    op_id VARCHAR NOT NULL,
    territory_id VARCHAR NOT NULL,
    supersedes_id VARCHAR,
    valid_from DATE,
    valid_to DATE,
    source_locator VARCHAR NOT NULL,
    method VARCHAR NOT NULL,
    certainty VARCHAR NOT NULL,
    coverage VARCHAR NOT NULL,
    state VARCHAR NOT NULL,
    approved_at TIMESTAMP WITH TIME ZONE,
    notes VARCHAR,
    id VARCHAR NOT NULL,
    version INTEGER NOT NULL,
    contract_id VARCHAR NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_arm2_contract_cell_ver_identity CHECK (id ~ '^CONTRACT-CELL-VER-[0-9]{6,}$' AND version > 0),
    UNIQUE (id, contract_id),
    FOREIGN KEY(op_id, contract_id) REFERENCES arm2_contract_ops (id, contract_id),
    FOREIGN KEY(supersedes_id, contract_id) REFERENCES arm2_contract_cell_versions (id, contract_id) DEFERRABLE INITIALLY DEFERRED,
    CONSTRAINT ck_arm2_contract_cell_period CHECK (valid_to IS NULL OR (valid_from IS NOT NULL AND valid_from < valid_to)),
    CONSTRAINT ck_arm2_contract_cell_state CHECK ((state='DRAFT' AND approved_at IS NULL) OR (state IN ('APPROVED','HISTORICAL') AND approved_at IS NOT NULL AND valid_from IS NOT NULL)),
    FOREIGN KEY(territory_id) REFERENCES arm2_territories (id),
    FOREIGN KEY(contract_id) REFERENCES arm2_contracts (id)
)""",
    """CREATE INDEX ix_arm2_contract_cell_versions_contract_id ON arm2_contract_cell_versions (contract_id)""",
    """CREATE INDEX ix_arm2_contract_cell_versions_op_id ON arm2_contract_cell_versions (op_id)""",
    """CREATE INDEX ix_arm2_contract_cell_versions_territory_id ON arm2_contract_cell_versions (territory_id)""",
    """CREATE TABLE arm2_contract_rcs (
    stage_id VARCHAR NOT NULL,
    position VARCHAR,
    source_mk_rc_id VARCHAR,
    id VARCHAR NOT NULL,
    version INTEGER NOT NULL,
    contract_id VARCHAR NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_arm2_contract_rc_identity CHECK (id ~ '^CONTRACT-RC-[0-9]{6,}$' AND version > 0),
    UNIQUE (id, contract_id),
    FOREIGN KEY(stage_id, contract_id) REFERENCES arm2_contract_stages (id, contract_id),
    FOREIGN KEY(source_mk_rc_id) REFERENCES arm2_contract_rcs (id) DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY(contract_id) REFERENCES arm2_contracts (id)
)""",
    """CREATE INDEX ix_arm2_contract_rcs_contract_id ON arm2_contract_rcs (contract_id)""",
    """CREATE INDEX ix_arm2_contract_rcs_source_mk_rc_id ON arm2_contract_rcs (source_mk_rc_id)""",
    """CREATE INDEX ix_arm2_contract_rcs_stage_id ON arm2_contract_rcs (stage_id)""",
    """CREATE TABLE arm2_contract_allocations (
    source_mk_rc_id VARCHAR NOT NULL,
    sub_rc_id VARCHAR NOT NULL,
    id VARCHAR NOT NULL,
    version INTEGER NOT NULL,
    contract_id VARCHAR NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_arm2_contract_alloc_identity CHECK (id ~ '^CONTRACT-ALLOC-[0-9]{6,}$' AND version > 0),
    UNIQUE (id, contract_id),
    FOREIGN KEY(sub_rc_id, contract_id) REFERENCES arm2_contract_rcs (id, contract_id),
    FOREIGN KEY(source_mk_rc_id) REFERENCES arm2_contract_rcs (id),
    FOREIGN KEY(contract_id) REFERENCES arm2_contracts (id)
)""",
    """CREATE INDEX ix_arm2_contract_allocations_contract_id ON arm2_contract_allocations (contract_id)""",
    """CREATE INDEX ix_arm2_contract_allocations_source_mk_rc_id ON arm2_contract_allocations (source_mk_rc_id)""",
    """CREATE INDEX ix_arm2_contract_allocations_sub_rc_id ON arm2_contract_allocations (sub_rc_id)""",
    """CREATE TABLE arm2_contract_cell_items (
    version_id VARCHAR NOT NULL,
    cell_id VARCHAR NOT NULL,
    numerator BIGINT,
    denominator BIGINT,
    volume NUMERIC,
    id VARCHAR NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_arm2_contract_cell_item_identity CHECK (id ~ '^CONTRACT-CELL-ITEM-[0-9]{6,}$' AND version > 0),
    UNIQUE (version_id, cell_id),
    CONSTRAINT ck_arm2_contract_cell_share CHECK ((numerator IS NULL AND denominator IS NULL) OR (numerator >= 0 AND denominator > 0 AND volume IS NULL AND numerator IS NOT NULL AND denominator IS NOT NULL)),
    CONSTRAINT ck_arm2_contract_cell_volume CHECK (volume IS NULL OR volume >= 0),
    FOREIGN KEY(version_id) REFERENCES arm2_contract_cell_versions (id),
    FOREIGN KEY(cell_id) REFERENCES arm2_cells (id)
)""",
    """CREATE INDEX ix_arm2_contract_cell_items_cell_id ON arm2_contract_cell_items (cell_id)""",
    """CREATE INDEX ix_arm2_contract_cell_items_version_id ON arm2_contract_cell_items (version_id)""",
    """CREATE TABLE arm2_contract_revisions (
    predecessor_id VARCHAR,
    basis_kind VARCHAR NOT NULL,
    basis_document_id VARCHAR,
    basis_document_revision_id VARCHAR,
    document_date DATE,
    signed_on DATE,
    effective_from DATE,
    approved_at TIMESTAMP WITH TIME ZONE,
    signed_amount NUMERIC,
    state VARCHAR NOT NULL,
    id VARCHAR NOT NULL,
    version INTEGER NOT NULL,
    contract_id VARCHAR NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_arm2_contract_rev_identity CHECK (id ~ '^CONTRACT-REV-[0-9]{6,}$' AND version > 0),
    UNIQUE (id, contract_id),
    FOREIGN KEY(predecessor_id, contract_id) REFERENCES arm2_contract_revisions (id, contract_id) DEFERRABLE INITIALLY DEFERRED,
    CONSTRAINT ck_arm2_contract_basis CHECK ((basis_kind='ORIGINAL' AND predecessor_id IS NULL) OR (basis_kind='AMENDMENT' AND (predecessor_id IS NOT NULL OR (basis_document_revision_id IS NOT NULL AND basis_document_id IS NOT NULL AND effective_from IS NOT NULL AND document_date IS NOT NULL)))),
    CONSTRAINT ck_arm2_contract_revision_state CHECK (state IN ('DRAFT','APPROVED','HISTORICAL')),
    CONSTRAINT ck_arm2_contract_revision_approval CHECK ((state='DRAFT' AND approved_at IS NULL) OR (state<>'DRAFT' AND approved_at IS NOT NULL AND effective_from IS NOT NULL AND basis_document_id IS NOT NULL AND basis_document_revision_id IS NOT NULL AND signed_amount IS NOT NULL)),
    FOREIGN KEY(basis_document_id) REFERENCES arm2_documents (id),
    FOREIGN KEY(basis_document_revision_id) REFERENCES arm2_document_revisions (id),
    FOREIGN KEY(contract_id) REFERENCES arm2_contracts (id)
)""",
    """CREATE INDEX ix_arm2_contract_revisions_basis_document_id ON arm2_contract_revisions (basis_document_id)""",
    """CREATE INDEX ix_arm2_contract_revisions_basis_document_revision_id ON arm2_contract_revisions (basis_document_revision_id)""",
    """CREATE INDEX ix_arm2_contract_revisions_contract_id ON arm2_contract_revisions (contract_id)""",
    """CREATE TABLE arm2_contract_allocation_terms (
    id BIGSERIAL NOT NULL,
    allocation_id VARCHAR NOT NULL,
    supersedes_id BIGINT,
    area_id VARCHAR,
    transfer_method VARCHAR NOT NULL,
    role VARCHAR NOT NULL,
    numerator BIGINT,
    denominator BIGINT,
    amount NUMERIC,
    stage_limit NUMERIC,
    withdrawal_reason VARCHAR,
    revision_id VARCHAR NOT NULL,
    valid_from DATE NOT NULL,
    valid_to DATE,
    source_locator VARCHAR NOT NULL,
    contract_id VARCHAR NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(revision_id, contract_id) REFERENCES arm2_contract_revisions (id, contract_id),
    FOREIGN KEY(allocation_id, contract_id) REFERENCES arm2_contract_allocations (id, contract_id),
    CHECK (valid_to IS NULL OR valid_from < valid_to),
    CONSTRAINT ck_arm2_contract_alloc_role CHECK (role IN ('QUANTIFIED_TRANSFER','TERRITORY_ACCESS')),
    CONSTRAINT ck_arm2_contract_alloc_limit CHECK (stage_limit IS NULL OR (stage_limit >= 0 AND area_id IS NULL)),
    FOREIGN KEY(supersedes_id) REFERENCES arm2_contract_allocation_terms (id),
    FOREIGN KEY(area_id) REFERENCES arm2_contract_areas (id),
    FOREIGN KEY(contract_id) REFERENCES arm2_contracts (id)
)""",
    """CREATE INDEX ix_arm2_contract_allocation_terms_allocation_id ON arm2_contract_allocation_terms (allocation_id)""",
    """CREATE INDEX ix_arm2_contract_allocation_terms_area_id ON arm2_contract_allocation_terms (area_id)""",
    """CREATE INDEX ix_arm2_contract_allocation_terms_contract_id ON arm2_contract_allocation_terms (contract_id)""",
    """CREATE INDEX ix_arm2_contract_allocation_terms_revision_id ON arm2_contract_allocation_terms (revision_id)""",
    """CREATE TABLE arm2_contract_area_terms (
    id BIGSERIAL NOT NULL,
    area_id VARCHAR NOT NULL,
    supersedes_id BIGINT,
    revision_id VARCHAR NOT NULL,
    valid_from DATE NOT NULL,
    valid_to DATE,
    source_locator VARCHAR NOT NULL,
    contract_id VARCHAR NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(revision_id, contract_id) REFERENCES arm2_contract_revisions (id, contract_id),
    FOREIGN KEY(area_id, contract_id) REFERENCES arm2_contract_areas (id, contract_id),
    CHECK (valid_to IS NULL OR valid_from < valid_to),
    FOREIGN KEY(supersedes_id) REFERENCES arm2_contract_area_terms (id),
    FOREIGN KEY(contract_id) REFERENCES arm2_contracts (id)
)""",
    """CREATE INDEX ix_arm2_contract_area_terms_area_id ON arm2_contract_area_terms (area_id)""",
    """CREATE INDEX ix_arm2_contract_area_terms_contract_id ON arm2_contract_area_terms (contract_id)""",
    """CREATE INDEX ix_arm2_contract_area_terms_revision_id ON arm2_contract_area_terms (revision_id)""",
    """CREATE TABLE arm2_contract_op_values (
    op_id VARCHAR NOT NULL,
    area_id VARCHAR NOT NULL,
    supersedes_id VARCHAR,
    status VARCHAR NOT NULL,
    value NUMERIC,
    printed_total NUMERIC,
    id VARCHAR NOT NULL,
    version INTEGER NOT NULL,
    revision_id VARCHAR NOT NULL,
    valid_from DATE NOT NULL,
    valid_to DATE,
    source_locator VARCHAR NOT NULL,
    contract_id VARCHAR NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_arm2_contract_op_value_identity CHECK (id ~ '^CONTRACT-OP-VALUE-[0-9]{6,}$' AND version > 0),
    FOREIGN KEY(revision_id, contract_id) REFERENCES arm2_contract_revisions (id, contract_id),
    FOREIGN KEY(op_id, contract_id) REFERENCES arm2_contract_ops (id, contract_id),
    CHECK (valid_to IS NULL OR valid_from < valid_to),
    FOREIGN KEY(area_id, contract_id) REFERENCES arm2_contract_areas (id, contract_id),
    UNIQUE (op_id, area_id, revision_id, valid_from),
    CONSTRAINT ck_arm2_contract_op_value CHECK ((status='MISSING' AND value IS NULL) OR (status='EXPLICIT_ZERO' AND value=0 AND value IS NOT NULL) OR (status='VALUE' AND value>0 AND value IS NOT NULL)),
    FOREIGN KEY(supersedes_id) REFERENCES arm2_contract_op_values (id) DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY(contract_id) REFERENCES arm2_contracts (id)
)""",
    """CREATE INDEX ix_arm2_contract_op_values_area_id ON arm2_contract_op_values (area_id)""",
    """CREATE INDEX ix_arm2_contract_op_values_contract_id ON arm2_contract_op_values (contract_id)""",
    """CREATE INDEX ix_arm2_contract_op_values_op_id ON arm2_contract_op_values (op_id)""",
    """CREATE INDEX ix_arm2_contract_op_values_revision_id ON arm2_contract_op_values (revision_id)""",
    """CREATE TABLE arm2_contract_rc_terms (
    id BIGSERIAL NOT NULL,
    rc_id VARCHAR NOT NULL,
    supersedes_id BIGINT,
    source_mk_term_id BIGINT,
    name VARCHAR NOT NULL,
    work_id VARCHAR,
    unit_id VARCHAR,
    area_id VARCHAR,
    basis NUMERIC,
    volume NUMERIC NOT NULL,
    tariff NUMERIC NOT NULL,
    amount NUMERIC NOT NULL,
    multiplicity NUMERIC,
    recurrence_text VARCHAR,
    coefficient NUMERIC,
    scope_level VARCHAR NOT NULL,
    method VARCHAR NOT NULL,
    base_scale INTEGER,
    volume_scale INTEGER,
    money_scale INTEGER,
    proportion_numerator BIGINT,
    proportion_denominator BIGINT,
    revision_id VARCHAR NOT NULL,
    valid_from DATE NOT NULL,
    valid_to DATE,
    source_locator VARCHAR NOT NULL,
    contract_id VARCHAR NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(revision_id, contract_id) REFERENCES arm2_contract_revisions (id, contract_id),
    FOREIGN KEY(rc_id, contract_id) REFERENCES arm2_contract_rcs (id, contract_id),
    CHECK (valid_to IS NULL OR valid_from < valid_to),
    FOREIGN KEY(area_id, contract_id) REFERENCES arm2_contract_areas (id, contract_id),
    UNIQUE (id, contract_id),
    CONSTRAINT ck_arm2_contract_rc_scope CHECK (scope_level IN ('STAGE','AREA','CELL')),
    CONSTRAINT ck_arm2_contract_rc_scale CHECK (base_scale BETWEEN 0 AND 18 AND volume_scale BETWEEN 0 AND 18 AND money_scale BETWEEN 0 AND 18),
    CONSTRAINT ck_arm2_contract_rc_positive CHECK (volume >= 0 AND tariff >= 0 AND amount >= 0),
    FOREIGN KEY(supersedes_id) REFERENCES arm2_contract_rc_terms (id),
    FOREIGN KEY(source_mk_term_id) REFERENCES arm2_contract_rc_terms (id),
    FOREIGN KEY(work_id) REFERENCES arm2_works (id),
    FOREIGN KEY(unit_id) REFERENCES arm2_units (id),
    FOREIGN KEY(contract_id) REFERENCES arm2_contracts (id)
)""",
    """CREATE INDEX ix_arm2_contract_rc_terms_area_id ON arm2_contract_rc_terms (area_id)""",
    """CREATE INDEX ix_arm2_contract_rc_terms_contract_id ON arm2_contract_rc_terms (contract_id)""",
    """CREATE INDEX ix_arm2_contract_rc_terms_rc_id ON arm2_contract_rc_terms (rc_id)""",
    """CREATE INDEX ix_arm2_contract_rc_terms_revision_id ON arm2_contract_rc_terms (revision_id)""",
    """CREATE INDEX ix_arm2_contract_rc_terms_unit_id ON arm2_contract_rc_terms (unit_id)""",
    """CREATE INDEX ix_arm2_contract_rc_terms_work_id ON arm2_contract_rc_terms (work_id)""",
    """CREATE TABLE arm2_contract_stage_terms (
    id BIGSERIAL NOT NULL,
    stage_id VARCHAR NOT NULL,
    supersedes_id BIGINT,
    approved_amount NUMERIC NOT NULL,
    revision_id VARCHAR NOT NULL,
    valid_from DATE NOT NULL,
    valid_to DATE,
    source_locator VARCHAR NOT NULL,
    contract_id VARCHAR NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(revision_id, contract_id) REFERENCES arm2_contract_revisions (id, contract_id),
    FOREIGN KEY(stage_id, contract_id) REFERENCES arm2_contract_stages (id, contract_id),
    CHECK (valid_to IS NULL OR valid_from < valid_to),
    FOREIGN KEY(supersedes_id) REFERENCES arm2_contract_stage_terms (id),
    FOREIGN KEY(contract_id) REFERENCES arm2_contracts (id)
)""",
    """CREATE INDEX ix_arm2_contract_stage_terms_contract_id ON arm2_contract_stage_terms (contract_id)""",
    """CREATE INDEX ix_arm2_contract_stage_terms_revision_id ON arm2_contract_stage_terms (revision_id)""",
    """CREATE INDEX ix_arm2_contract_stage_terms_stage_id ON arm2_contract_stage_terms (stage_id)""",
    """CREATE TABLE arm2_contract_cell_version_basis (
    version_id VARCHAR NOT NULL,
    op_value_id VARCHAR NOT NULL,
    PRIMARY KEY (version_id, op_value_id),
    FOREIGN KEY(version_id) REFERENCES arm2_contract_cell_versions (id),
    FOREIGN KEY(op_value_id) REFERENCES arm2_contract_op_values (id)
)""",
    """CREATE INDEX ix_arm2_contract_cell_version_basis_op_value_id ON arm2_contract_cell_version_basis (op_value_id)""",
    """CREATE TABLE arm2_contract_rc_operands (
    terms_id BIGINT NOT NULL,
    position INTEGER NOT NULL,
    op_id VARCHAR,
    rc_id VARCHAR,
    area_id VARCHAR,
    numerator BIGINT NOT NULL,
    denominator BIGINT NOT NULL,
    contract_id VARCHAR NOT NULL,
    PRIMARY KEY (terms_id, position),
    FOREIGN KEY(terms_id, contract_id) REFERENCES arm2_contract_rc_terms (id, contract_id),
    FOREIGN KEY(op_id, contract_id) REFERENCES arm2_contract_ops (id, contract_id),
    FOREIGN KEY(rc_id, contract_id) REFERENCES arm2_contract_rcs (id, contract_id),
    FOREIGN KEY(area_id, contract_id) REFERENCES arm2_contract_areas (id, contract_id),
    CONSTRAINT ck_arm2_contract_rc_operand CHECK ((op_id IS NULL) <> (rc_id IS NULL) AND numerator > 0 AND denominator > 0),
    FOREIGN KEY(contract_id) REFERENCES arm2_contracts (id)
)""",
    """CREATE INDEX ix_arm2_contract_rc_operands_area_id ON arm2_contract_rc_operands (area_id)""",
    """CREATE INDEX ix_arm2_contract_rc_operands_contract_id ON arm2_contract_rc_operands (contract_id)""",
    """CREATE INDEX ix_arm2_contract_rc_operands_op_id ON arm2_contract_rc_operands (op_id)""",
    """CREATE INDEX ix_arm2_contract_rc_operands_rc_id ON arm2_contract_rc_operands (rc_id)""",
)


def _history(kinds):
    table = "arm2_history_events"
    for suffix in ("type", "id"):
        op.drop_constraint(f"ck_arm2_history_object_{suffix}", table, type_="check")
    op.create_check_constraint("ck_arm2_history_object_type", table, f"object_type IN {kinds!r}")
    op.create_check_constraint(
        "ck_arm2_history_object_id", table,
        " OR ".join(f"(object_type = '{kind}' AND object_id ~ '^{kind}-[0-9]{{6,}}$')" for kind in kinds),
    )


def _document_parents(*, include_contract):
    from itertools import combinations

    kinds = ("CP", "ORG", "VEH", "CONTRACT") if include_contract else ("CP", "ORG", "VEH")
    parents = " OR ".join(f"(parent_type='{kind}' AND parent_id ~ '^{kind}-[0-9]{{6,}}$')" for kind in kinds)
    sets = [
        "'[\"" + '\",\"'.join(group) + "\"]'::jsonb"
        for size in range(1, len(kinds) + 1)
        for group in combinations(kinds, size)
    ]
    for table, constraint, predicate in (
        ("arm2_documents", "ck_arm2_documents_parent", parents),
        ("arm2_document_revision_contexts", "ck_arm2_revision_context_parent", parents),
        ("arm2_document_kinds", "ck_arm2_document_kinds_parents",
         "applicable_object_types IN (" + ", ".join(sets) + ")"),
    ):
        op.drop_constraint(constraint, table, type_="check")
        op.create_check_constraint(constraint, table, predicate)
    for table, fk in (
        ("arm2_documents", "fk_arm2_documents_contract"),
        ("arm2_document_revision_contexts", "fk_arm2_revision_context_contract"),
    ):
        if include_contract:
            op.add_column(table, sa.Column(
                "_contract", sa.String(), sa.Computed("CASE WHEN parent_type='CONTRACT' THEN parent_id END", persisted=True),
            ))
            op.create_foreign_key(fk, table, "arm2_contracts", ["_contract"], ["id"], ondelete="RESTRICT")
        else:
            op.drop_column(table, "_contract")


def _condition_guards():
    op.execute("""
        CREATE FUNCTION arm2_guard_contract_conditions() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE prior_state text; next_state text;
        BEGIN
            IF TG_OP <> 'INSERT' THEN
                SELECT state INTO prior_state FROM arm2_contract_revisions WHERE id=OLD.revision_id FOR SHARE;
                IF prior_state <> 'DRAFT' THEN
                    RAISE EXCEPTION 'Cannot modify an approved contract condition' USING ERRCODE='23514';
                END IF;
            END IF;
            IF TG_OP <> 'DELETE' THEN
                SELECT state INTO next_state FROM arm2_contract_revisions WHERE id=NEW.revision_id FOR SHARE;
                IF next_state <> 'DRAFT' THEN
                    RAISE EXCEPTION 'Cannot add to an approved contract revision' USING ERRCODE='23514';
                END IF;
            END IF;
            IF TG_OP='DELETE' THEN RETURN OLD; END IF;
            RETURN NEW;
        END; $$
    """)
    for table in ("stage_terms", "area_terms", "rc_terms", "allocation_terms", "op_values"):
        op.execute(
            "CREATE TRIGGER arm2_contract_condition_guard BEFORE INSERT OR UPDATE OR DELETE ON "
            f"arm2_contract_{table} FOR EACH ROW EXECUTE FUNCTION arm2_guard_contract_conditions()"
        )
    op.execute("""
        CREATE FUNCTION arm2_guard_contract_operands() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE owner_state text; old_id bigint; new_id bigint;
        BEGIN
            IF TG_OP <> 'INSERT' THEN old_id := OLD.terms_id; END IF;
            IF TG_OP <> 'DELETE' THEN new_id := NEW.terms_id; END IF;
            FOR owner_state IN
                SELECT revision.state FROM arm2_contract_revisions revision
                JOIN arm2_contract_rc_terms terms ON terms.revision_id=revision.id
                WHERE terms.id IN (old_id,new_id) ORDER BY revision.id FOR SHARE OF revision
            LOOP
                IF owner_state <> 'DRAFT' THEN
                    RAISE EXCEPTION 'Cannot modify approved rate operands' USING ERRCODE='23514';
                END IF;
            END LOOP;
            IF TG_OP='DELETE' THEN RETURN OLD; END IF;
            RETURN NEW;
        END; $$
    """)
    op.execute("""
        CREATE TRIGGER arm2_contract_operand_guard BEFORE INSERT OR UPDATE OR DELETE ON arm2_contract_rc_operands
        FOR EACH ROW EXECUTE FUNCTION arm2_guard_contract_operands()
    """)
    op.execute("""
        CREATE FUNCTION arm2_guard_contract_distribution() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE owner_state text; old_id text; new_id text;
        BEGIN
            IF TG_OP <> 'INSERT' THEN old_id := OLD.version_id; END IF;
            IF TG_OP <> 'DELETE' THEN new_id := NEW.version_id; END IF;
            FOR owner_state IN
                SELECT state FROM arm2_contract_cell_versions WHERE id IN (old_id,new_id) ORDER BY id FOR SHARE
            LOOP
                IF owner_state <> 'DRAFT' THEN
                    RAISE EXCEPTION 'Cannot modify an approved cell distribution' USING ERRCODE='23514';
                END IF;
            END LOOP;
            IF TG_OP='DELETE' THEN RETURN OLD; END IF;
            RETURN NEW;
        END; $$
    """)
    for table in ("cell_items", "cell_version_basis"):
        op.execute(
            "CREATE TRIGGER arm2_contract_distribution_guard BEFORE INSERT OR UPDATE OR DELETE ON "
            f"arm2_contract_{table} FOR EACH ROW EXECUTE FUNCTION arm2_guard_contract_distribution()"
        )


def upgrade():
    # A full upgrade may still carry deferred FK events from the measurement seed.
    op.execute("SET CONSTRAINTS fk_arm2_unit_group_base IMMEDIATE")
    for table in ("arm2_unit_groups", "arm2_units"):
        op.add_column(table, sa.Column("archive_state", sa.String(), server_default="ACTIVE", nullable=False))
        op.create_check_constraint(f"ck_{table}_archive_state", table, "archive_state IN ('ACTIVE', 'ARCHIVED')")
    for kind in NEW_TYPES:
        op.execute(f"CREATE SEQUENCE arm2_{kind.lower().replace('-', '_')}_id_seq AS bigint")
    for statement in DDL:
        op.execute(statement)
    op.add_column("arm2_contracts", sa.Column("revision_epoch", sa.Integer(), server_default="0", nullable=False))
    op.execute("ALTER TABLE arm2_contract_revisions ADD COLUMN authored_conditions jsonb NOT NULL DEFAULT '[]'::jsonb")
    op.execute("ALTER TABLE arm2_contract_cell_versions ADD COLUMN basis_ids jsonb NOT NULL DEFAULT '[]'::jsonb")
    op.add_column("arm2_contract_rc_terms", sa.Column("area_order", sa.Integer()))
    op.add_column("arm2_contract_rc_terms", sa.Column("rounding_delta", sa.Numeric()))
    op.add_column("arm2_contract_rc_terms", sa.Column("rounding_reason", sa.String()))
    op.create_check_constraint("ck_arm2_contract_rc_rounding_evidence", "arm2_contract_rc_terms",
        "rounding_delta IS NULL OR (area_id IS NOT NULL AND area_order IS NOT NULL AND rounding_reason IS NOT NULL)")
    op.create_table(
        "arm2_contract_import_receipts",
        sa.Column("target", sa.String(), primary_key=True),
        sa.Column("manifest_sha256", sa.String(64), nullable=False, unique=True),
        sa.Column("principal_id", sa.Integer(), nullable=False),
        sa.Column("result", sa.dialects.postgresql.JSONB(), nullable=False),
        sa.CheckConstraint("target='arm2-issue101-test' AND manifest_sha256 ~ '^[0-9a-f]{64}$' AND principal_id > 0"),
    )
    _history(PREVIOUS_TYPES + NEW_TYPES)
    _document_parents(include_contract=True)
    _condition_guards()


def downgrade():
    db = op.get_bind()
    receipt = "arm2_contract_import_receipts"
    op.execute("LOCK TABLE " + ", ".join(sorted((*TABLES, receipt, "arm2_history_events"))) + " IN SHARE ROW EXCLUSIVE MODE")
    for name in (*TABLES, receipt):
        if db.scalar(sa.text(f"SELECT EXISTS (SELECT FROM {name})")):
            raise RuntimeError("0080 downgrade refused: contractual data exists")
    if db.scalar(sa.text(f"SELECT EXISTS (SELECT FROM arm2_history_events WHERE object_type IN {NEW_TYPES!r})")):
        raise RuntimeError("0080 downgrade refused: contractual history exists")
    if db.scalar(sa.text(
        "SELECT EXISTS (SELECT 1 FROM arm2_history_events "
        "WHERE object_type IN ('UNIT', 'UNIT-GRP') AND changes ? 'archive_state')"
    )):
        raise RuntimeError("0080 downgrade refused: measurement archive history exists")
    if db.scalar(sa.text(
        "SELECT EXISTS (SELECT 1 FROM arm2_document_kinds WHERE applicable_object_types ? 'CONTRACT')"
    )):
        raise RuntimeError("0080 downgrade refused: contract document types exist")
    _document_parents(include_contract=False)
    _history(PREVIOUS_TYPES)
    op.drop_table(receipt)
    for name in reversed(TABLES):
        op.drop_table(name)
    op.execute("DROP FUNCTION arm2_guard_contract_conditions()")
    op.execute("DROP FUNCTION arm2_guard_contract_operands()")
    op.execute("DROP FUNCTION arm2_guard_contract_distribution()")
    for kind in reversed(NEW_TYPES):
        op.execute(f"DROP SEQUENCE arm2_{kind.lower().replace('-', '_')}_id_seq")
    for table in ("arm2_units", "arm2_unit_groups"):
        op.drop_column(table, "archive_state")
