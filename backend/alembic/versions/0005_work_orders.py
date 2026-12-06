"""Work orders, status history, assignments, task snapshots, comments, interventions, downtime; plan generation function.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-06 09:11:55.231200
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0005'
down_revision: str | None = '0004'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


UPGRADE_SQL = r"""
-- References: WO-<year>-<seq>, assigned server-side.
CREATE TRIGGER trg_work_orders_reference
    BEFORE INSERT ON public.work_orders
    FOR EACH ROW EXECUTE FUNCTION app.assign_reference('work_order', 'WO');

-- Status history (FR-09: significant status changes auditable; feeds MTTR).
CREATE FUNCTION app.trg_work_order_status_history() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF TG_OP = 'INSERT' OR NEW.status IS DISTINCT FROM OLD.status THEN
        INSERT INTO public.work_order_status_history
            (company_id, work_order_id, from_status, to_status, changed_by_membership_id, note)
        VALUES (
            NEW.company_id,
            NEW.id,
            CASE WHEN TG_OP = 'UPDATE' THEN OLD.status END,
            NEW.status,
            app.current_membership_id(),
            NULLIF(current_setting('app.status_change_note', true), '')
        );
    END IF;
    RETURN NULL;
END
$$;

CREATE TRIGGER trg_work_orders_status_history
    AFTER INSERT OR UPDATE OF status ON public.work_orders
    FOR EACH ROW EXECUTE FUNCTION app.trg_work_order_status_history();
-- Re-owned after CREATE TRIGGER (creating a trigger needs EXECUTE on the function).
ALTER FUNCTION app.trg_work_order_status_history() OWNER TO maintenai_security;

-- Downtime intervals of one piece of equipment may not overlap (no double counting).
ALTER TABLE public.equipment_downtime_events
    ADD CONSTRAINT ex_equipment_downtime_events_no_overlap
    EXCLUDE USING gist (
        company_id WITH =,
        equipment_id WITH =,
        tstzrange(started_at, ended_at, '[)') WITH &&
    );

-- Idempotent generation of a preventive work order from a plan occurrence, with a
-- snapshot of the plan's checklist. SECURITY INVOKER: runs under the caller's RLS.
CREATE FUNCTION app.create_work_order_from_plan(p_plan_id uuid, p_due_date date)
RETURNS uuid
LANGUAGE plpgsql VOLATILE
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_plan public.maintenance_plans%ROWTYPE;
    v_tz text;
    v_wo uuid;
BEGIN
    SELECT * INTO v_plan FROM public.maintenance_plans WHERE id = p_plan_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'maintenance plan not found' USING ERRCODE = 'P0002';
    END IF;
    IF NOT v_plan.is_active THEN
        RAISE EXCEPTION 'maintenance plan is inactive' USING ERRCODE = '22023';
    END IF;

    -- Fast path (also avoids consuming a reference number for a duplicate).
    SELECT id INTO v_wo FROM public.work_orders
    WHERE plan_id = p_plan_id AND plan_due_date = p_due_date;
    IF FOUND THEN
        RETURN v_wo;
    END IF;

    SELECT c.timezone INTO v_tz FROM public.companies c WHERE c.id = v_plan.company_id;

    INSERT INTO public.work_orders
        (company_id, equipment_id, plan_id, plan_due_date, created_by_membership_id,
         title, description, work_type, priority, status, due_at)
    VALUES
        (v_plan.company_id, v_plan.equipment_id, v_plan.id, p_due_date, app.current_membership_id(),
         v_plan.name, v_plan.description, 'preventive', 'medium',
         CASE WHEN v_plan.assigned_membership_id IS NULL THEN 'pending' ELSE 'assigned' END,
         ((p_due_date + 1)::timestamp AT TIME ZONE v_tz))   -- end of the due day, company time
    ON CONFLICT (plan_id, plan_due_date) WHERE plan_id IS NOT NULL DO NOTHING
    RETURNING id INTO v_wo;

    IF v_wo IS NULL THEN  -- lost a race with a concurrent generator
        SELECT id INTO v_wo FROM public.work_orders
        WHERE plan_id = p_plan_id AND plan_due_date = p_due_date;
        RETURN v_wo;
    END IF;

    INSERT INTO public.work_order_tasks
        (company_id, work_order_id, source_plan_task_id, description, sequence_number)
    SELECT t.company_id, v_wo, t.id, t.description, t.sequence_number
    FROM public.maintenance_plan_tasks t
    WHERE t.company_id = v_plan.company_id AND t.plan_id = v_plan.id;

    IF v_plan.assigned_membership_id IS NOT NULL THEN
        INSERT INTO public.work_order_assignments (company_id, work_order_id, membership_id)
        VALUES (v_plan.company_id, v_wo, v_plan.assigned_membership_id);
    END IF;

    RETURN v_wo;
END
$$;
COMMENT ON FUNCTION app.create_work_order_from_plan(uuid, date) IS
  'Creates (or returns the existing) preventive work order for one plan occurrence and snapshots the checklist.';
"""

DOWNGRADE_SQL = r"""
DROP FUNCTION app.create_work_order_from_plan(uuid, date);
ALTER TABLE public.equipment_downtime_events DROP CONSTRAINT ex_equipment_downtime_events_no_overlap;
DROP TRIGGER trg_work_orders_status_history ON public.work_orders;
SET LOCAL ROLE maintenai_security;
DROP FUNCTION app.trg_work_order_status_history();
RESET ROLE;
DROP TRIGGER trg_work_orders_reference ON public.work_orders;
"""


def upgrade() -> None:
    # ### commands auto generated by Alembic - please adjust! ###
    op.create_table('work_orders',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('company_id', sa.Uuid(), nullable=False),
    sa.Column('reference', sa.String(length=32), server_default=sa.FetchedValue(), nullable=False),
    sa.Column('equipment_id', sa.Uuid(), nullable=False),
    sa.Column('request_id', sa.Uuid(), nullable=True),
    sa.Column('plan_id', sa.Uuid(), nullable=True),
    sa.Column('plan_due_date', sa.Date(), nullable=True),
    sa.Column('created_by_membership_id', sa.Uuid(), nullable=True),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('work_type', sa.String(length=32), nullable=False),
    sa.Column('priority', sa.String(length=32), server_default='medium', nullable=False),
    sa.Column('status', sa.String(length=32), server_default='pending', nullable=False),
    sa.Column('due_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('cancelled_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('completion_summary', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("plan_id IS NULL OR work_type = 'preventive'", name=op.f('ck_work_orders_plan_implies_preventive')),
    sa.CheckConstraint("priority IN ('low', 'medium', 'high', 'critical')", name=op.f('ck_work_orders_priority_valid')),
    sa.CheckConstraint("status <> 'cancelled' OR cancelled_at IS NOT NULL", name=op.f('ck_work_orders_cancelled_requires_timestamp')),
    sa.CheckConstraint("status <> 'completed' OR (completed_at IS NOT NULL AND completion_summary IS NOT NULL AND length(btrim(completion_summary)) > 0)", name=op.f('ck_work_orders_completed_requires_summary')),
    sa.CheckConstraint("status IN ('pending', 'assigned', 'in_progress', 'on_hold', 'completed', 'cancelled')", name=op.f('ck_work_orders_status_valid')),
    sa.CheckConstraint("work_type IN ('preventive', 'corrective')", name=op.f('ck_work_orders_work_type_valid')),
    sa.CheckConstraint('(plan_id IS NULL) = (plan_due_date IS NULL)', name=op.f('ck_work_orders_plan_occurrence_pair')),
    sa.CheckConstraint('completed_at IS NULL OR started_at IS NULL OR completed_at >= started_at', name=op.f('ck_work_orders_completed_after_started')),
    sa.CheckConstraint('length(btrim(title)) > 0', name=op.f('ck_work_orders_title_not_blank')),
    sa.ForeignKeyConstraint(['company_id', 'created_by_membership_id'], ['company_memberships.company_id', 'company_memberships.id'], name=op.f('fk_work_orders_company_id_created_by_membership_id_company_memberships'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['company_id', 'equipment_id'], ['equipment.company_id', 'equipment.id'], name=op.f('fk_work_orders_company_id_equipment_id_equipment'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['company_id', 'plan_id'], ['maintenance_plans.company_id', 'maintenance_plans.id'], name=op.f('fk_work_orders_company_id_plan_id_maintenance_plans'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['company_id', 'request_id'], ['maintenance_requests.company_id', 'maintenance_requests.id'], name=op.f('fk_work_orders_company_id_request_id_maintenance_requests'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['company_id'], ['companies.id'], name=op.f('fk_work_orders_company_id_companies'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_work_orders')),
    sa.UniqueConstraint('company_id', 'id', name=op.f('uq_work_orders_company_id_id')),
    sa.UniqueConstraint('company_id', 'reference', name=op.f('uq_work_orders_company_id_reference'))
    )
    op.create_index('ix_work_orders_company_id_due_at', 'work_orders', ['company_id', 'due_at'], unique=False)
    op.create_index('ix_work_orders_company_id_equipment_id', 'work_orders', ['company_id', 'equipment_id', 'created_at'], unique=False)
    op.create_index('ix_work_orders_company_id_request_id', 'work_orders', ['company_id', 'request_id'], unique=False, postgresql_where=sa.text('request_id IS NOT NULL'))
    op.create_index('ix_work_orders_company_id_status', 'work_orders', ['company_id', 'status'], unique=False)
    op.create_index('uq_work_orders_plan_occurrence', 'work_orders', ['plan_id', 'plan_due_date'], unique=True, postgresql_where=sa.text('plan_id IS NOT NULL'))
    op.create_table('equipment_downtime_events',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('company_id', sa.Uuid(), nullable=False),
    sa.Column('equipment_id', sa.Uuid(), nullable=False),
    sa.Column('work_order_id', sa.Uuid(), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('is_planned', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('reason', sa.Text(), nullable=True),
    sa.Column('recorded_by_membership_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('ended_at IS NULL OR ended_at > started_at', name=op.f('ck_equipment_downtime_events_ended_after_started')),
    sa.ForeignKeyConstraint(['company_id', 'equipment_id'], ['equipment.company_id', 'equipment.id'], name=op.f('fk_equipment_downtime_events_company_id_equipment_id_equipment'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['company_id', 'recorded_by_membership_id'], ['company_memberships.company_id', 'company_memberships.id'], name=op.f('fk_equipment_downtime_events_company_id_recorded_by_membership_id_company_memberships'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['company_id', 'work_order_id'], ['work_orders.company_id', 'work_orders.id'], name=op.f('fk_equipment_downtime_events_company_id_work_order_id_work_orders'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['company_id'], ['companies.id'], name=op.f('fk_equipment_downtime_events_company_id_companies'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_equipment_downtime_events')),
    sa.UniqueConstraint('company_id', 'id', name=op.f('uq_equipment_downtime_events_company_id_id'))
    )
    op.create_index('ix_equipment_downtime_events_equipment', 'equipment_downtime_events', ['company_id', 'equipment_id', 'started_at'], unique=False)
    op.create_table('interventions',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('company_id', sa.Uuid(), nullable=False),
    sa.Column('work_order_id', sa.Uuid(), nullable=False),
    sa.Column('performed_by_membership_id', sa.Uuid(), nullable=False),
    sa.Column('work_performed', sa.Text(), nullable=False),
    sa.Column('failure_symptoms', sa.Text(), nullable=True),
    sa.Column('root_cause', sa.Text(), nullable=True),
    sa.Column('labor_minutes', sa.Integer(), nullable=True),
    sa.Column('labor_cost', sa.Numeric(precision=12, scale=2), server_default='0', nullable=False),
    sa.Column('other_cost', sa.Numeric(precision=12, scale=2), server_default='0', nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('completed_at IS NULL OR completed_at >= started_at', name=op.f('ck_interventions_completed_after_started')),
    sa.CheckConstraint('labor_cost >= 0', name=op.f('ck_interventions_labor_cost_non_negative')),
    sa.CheckConstraint('labor_minutes IS NULL OR labor_minutes >= 0', name=op.f('ck_interventions_labor_minutes_non_negative')),
    sa.CheckConstraint('length(btrim(work_performed)) > 0', name=op.f('ck_interventions_work_performed_not_blank')),
    sa.CheckConstraint('other_cost >= 0', name=op.f('ck_interventions_other_cost_non_negative')),
    sa.ForeignKeyConstraint(['company_id', 'performed_by_membership_id'], ['company_memberships.company_id', 'company_memberships.id'], name=op.f('fk_interventions_company_id_performed_by_membership_id_company_memberships'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['company_id', 'work_order_id'], ['work_orders.company_id', 'work_orders.id'], name=op.f('fk_interventions_company_id_work_order_id_work_orders'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['company_id'], ['companies.id'], name=op.f('fk_interventions_company_id_companies'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_interventions')),
    sa.UniqueConstraint('company_id', 'id', name=op.f('uq_interventions_company_id_id'))
    )
    op.create_index('ix_interventions_company_id_performed_by', 'interventions', ['company_id', 'performed_by_membership_id'], unique=False)
    op.create_index('ix_interventions_company_id_work_order_id', 'interventions', ['company_id', 'work_order_id'], unique=False)
    op.create_table('work_order_assignments',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('company_id', sa.Uuid(), nullable=False),
    sa.Column('work_order_id', sa.Uuid(), nullable=False),
    sa.Column('membership_id', sa.Uuid(), nullable=False),
    sa.Column('assigned_by_membership_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['company_id', 'assigned_by_membership_id'], ['company_memberships.company_id', 'company_memberships.id'], name=op.f('fk_work_order_assignments_company_id_assigned_by_membership_id_company_memberships'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['company_id', 'membership_id'], ['company_memberships.company_id', 'company_memberships.id'], name=op.f('fk_work_order_assignments_company_id_membership_id_company_memberships'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['company_id', 'work_order_id'], ['work_orders.company_id', 'work_orders.id'], name=op.f('fk_work_order_assignments_company_id_work_order_id_work_orders'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['company_id'], ['companies.id'], name=op.f('fk_work_order_assignments_company_id_companies'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_work_order_assignments')),
    sa.UniqueConstraint('company_id', 'id', name=op.f('uq_work_order_assignments_company_id_id')),
    sa.UniqueConstraint('work_order_id', 'membership_id', name=op.f('uq_work_order_assignments_work_order_id_membership_id'))
    )
    op.create_index('ix_work_order_assignments_company_id_membership_id', 'work_order_assignments', ['company_id', 'membership_id'], unique=False)
    op.create_table('work_order_comments',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('company_id', sa.Uuid(), nullable=False),
    sa.Column('work_order_id', sa.Uuid(), nullable=False),
    sa.Column('author_membership_id', sa.Uuid(), nullable=False),
    sa.Column('body', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('length(btrim(body)) > 0', name=op.f('ck_work_order_comments_body_not_blank')),
    sa.ForeignKeyConstraint(['company_id', 'author_membership_id'], ['company_memberships.company_id', 'company_memberships.id'], name=op.f('fk_work_order_comments_company_id_author_membership_id_company_memberships'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['company_id', 'work_order_id'], ['work_orders.company_id', 'work_orders.id'], name=op.f('fk_work_order_comments_company_id_work_order_id_work_orders'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['company_id'], ['companies.id'], name=op.f('fk_work_order_comments_company_id_companies'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_work_order_comments'))
    )
    op.create_index('ix_work_order_comments_work_order', 'work_order_comments', ['company_id', 'work_order_id', 'created_at'], unique=False)
    op.create_table('work_order_status_history',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('company_id', sa.Uuid(), nullable=False),
    sa.Column('work_order_id', sa.Uuid(), nullable=False),
    sa.Column('from_status', sa.String(length=32), nullable=True),
    sa.Column('to_status', sa.String(length=32), nullable=False),
    sa.Column('changed_by_membership_id', sa.Uuid(), nullable=True),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('changed_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("to_status IN ('pending', 'assigned', 'in_progress', 'on_hold', 'completed', 'cancelled')", name=op.f('ck_work_order_status_history_to_status_valid')),
    sa.ForeignKeyConstraint(['company_id', 'changed_by_membership_id'], ['company_memberships.company_id', 'company_memberships.id'], name=op.f('fk_work_order_status_history_company_id_changed_by_membership_id_company_memberships'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['company_id', 'work_order_id'], ['work_orders.company_id', 'work_orders.id'], name=op.f('fk_work_order_status_history_company_id_work_order_id_work_orders'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['company_id'], ['companies.id'], name=op.f('fk_work_order_status_history_company_id_companies'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_work_order_status_history'))
    )
    op.create_index('ix_work_order_status_history_work_order', 'work_order_status_history', ['company_id', 'work_order_id', 'changed_at'], unique=False)
    op.create_table('work_order_tasks',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('company_id', sa.Uuid(), nullable=False),
    sa.Column('work_order_id', sa.Uuid(), nullable=False),
    sa.Column('source_plan_task_id', sa.Uuid(), nullable=True),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('sequence_number', sa.Integer(), nullable=False),
    sa.Column('is_completed', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('completed_by_membership_id', sa.Uuid(), nullable=True),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('is_completed = (completed_at IS NOT NULL)', name=op.f('ck_work_order_tasks_completion_consistent')),
    sa.CheckConstraint('length(btrim(description)) > 0', name=op.f('ck_work_order_tasks_description_not_blank')),
    sa.CheckConstraint('sequence_number > 0', name=op.f('ck_work_order_tasks_sequence_positive')),
    sa.ForeignKeyConstraint(['company_id', 'completed_by_membership_id'], ['company_memberships.company_id', 'company_memberships.id'], name=op.f('fk_work_order_tasks_company_id_completed_by_membership_id_company_memberships'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['company_id', 'work_order_id'], ['work_orders.company_id', 'work_orders.id'], name=op.f('fk_work_order_tasks_company_id_work_order_id_work_orders'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['company_id'], ['companies.id'], name=op.f('fk_work_order_tasks_company_id_companies'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_work_order_tasks')),
    sa.UniqueConstraint('company_id', 'id', name=op.f('uq_work_order_tasks_company_id_id')),
    sa.UniqueConstraint('work_order_id', 'sequence_number', name=op.f('uq_work_order_tasks_work_order_id_sequence_number'))
    )
    # ### end Alembic commands ###
    op.execute(UPGRADE_SQL)


def downgrade() -> None:
    op.execute(DOWNGRADE_SQL)
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_table('work_order_tasks')
    op.drop_index('ix_work_order_status_history_work_order', table_name='work_order_status_history')
    op.drop_table('work_order_status_history')
    op.drop_index('ix_work_order_comments_work_order', table_name='work_order_comments')
    op.drop_table('work_order_comments')
    op.drop_index('ix_work_order_assignments_company_id_membership_id', table_name='work_order_assignments')
    op.drop_table('work_order_assignments')
    op.drop_index('ix_interventions_company_id_work_order_id', table_name='interventions')
    op.drop_index('ix_interventions_company_id_performed_by', table_name='interventions')
    op.drop_table('interventions')
    op.drop_index('ix_equipment_downtime_events_equipment', table_name='equipment_downtime_events')
    op.drop_table('equipment_downtime_events')
    op.drop_index('uq_work_orders_plan_occurrence', table_name='work_orders', postgresql_where=sa.text('plan_id IS NOT NULL'))
    op.drop_index('ix_work_orders_company_id_status', table_name='work_orders')
    op.drop_index('ix_work_orders_company_id_request_id', table_name='work_orders', postgresql_where=sa.text('request_id IS NOT NULL'))
    op.drop_index('ix_work_orders_company_id_equipment_id', table_name='work_orders')
    op.drop_index('ix_work_orders_company_id_due_at', table_name='work_orders')
    op.drop_table('work_orders')
    # ### end Alembic commands ###
