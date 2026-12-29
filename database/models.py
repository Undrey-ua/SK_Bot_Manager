from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Optional

from sqlalchemy import BigInteger, Boolean, Date, DateTime, ForeignKey, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class UserRole(str, Enum):
    """admin — один; leader — керівники; manager — регіональні; sales_manager — збут."""

    MANAGER = "manager"
    ADMIN = "admin"
    LEADER = "leader"
    SALES_MANAGER = "sales_manager"


class VisitType(str, Enum):
    PVH = "pvh"
    STAND = "stand"


class TaskType(str, Enum):
    STAND_CONTROL = "stand_control"
    PHOTO = "photo"
    ORDER = "order"
    PRICE_CONTROL = "price_control"
    SELLER_TRAINING = "seller_training"
    NEW_PRODUCTS = "new_products"
    INKASSATION = "inkassation"


TASK_LABELS: dict[TaskType, str] = {
    TaskType.STAND_CONTROL: "Контроль стенду",
    TaskType.PHOTO: "Фото",
    TaskType.ORDER: "Замовлення",
    TaskType.PRICE_CONTROL: "Контроль цін",
    TaskType.SELLER_TRAINING: "Навчання продавця",
    TaskType.NEW_PRODUCTS: "Презентація новинок",
    TaskType.INKASSATION: "Інкасація",
}

VISIT_TYPE_LABELS: dict[VisitType, str] = {
    VisitType.PVH: "ПВХ",
    VisitType.STAND: "Стенд",
}


class ManagerTaskKind(str, Enum):
    """Тип призначеної задачі (веб / бот — не плутати з TaskType візитів)."""

    GENERAL = "general"
    STAND_INSTALL = "stand_install"
    STAND_MOVE = "stand_move"
    DOCUMENTS = "documents"
    COMMUNICATION = "communication"


MANAGER_TASK_KIND_LABELS: dict[ManagerTaskKind, str] = {
    ManagerTaskKind.GENERAL: "Загальна",
    ManagerTaskKind.STAND_INSTALL: "Установка стендів",
    ManagerTaskKind.STAND_MOVE: "Переміщення стендів",
    ManagerTaskKind.DOCUMENTS: "Договори",
    ManagerTaskKind.COMMUNICATION: "Комунікація",
}

MANAGER_TASK_KIND_DEFAULT = ManagerTaskKind.GENERAL.value


class TaskWorkflowStatus(str, Enum):
    NEW = "new"
    IN_PROGRESS = "in_progress"
    WAITING = "waiting"
    DONE = "done"
    CANCELLED = "cancelled"


TASK_WORKFLOW_LABELS: dict[str, str] = {
    TaskWorkflowStatus.NEW.value: "Нова",
    TaskWorkflowStatus.IN_PROGRESS.value: "В роботі",
    TaskWorkflowStatus.WAITING.value: "Очікує",
    TaskWorkflowStatus.DONE.value: "Виконано",
    TaskWorkflowStatus.CANCELLED.value: "Скасовано",
}

TASK_WORKFLOW_DEFAULT = TaskWorkflowStatus.NEW.value
TASK_WORKFLOW_OPEN = frozenset(
    {
        TaskWorkflowStatus.NEW.value,
        TaskWorkflowStatus.IN_PROGRESS.value,
        TaskWorkflowStatus.WAITING.value,
    }
)


class TaskPriority(str, Enum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"


TASK_PRIORITY_LABELS: dict[str, str] = {
    TaskPriority.LOW.value: "Низький",
    TaskPriority.NORMAL.value: "Звичайний",
    TaskPriority.HIGH.value: "Високий",
}

TASK_PRIORITY_DEFAULT = TaskPriority.NORMAL.value


def normalize_task_workflow_status(status: str | None, *, completed: bool, cancelled: bool) -> str:
    raw = (status or "").strip()
    if raw in TASK_WORKFLOW_LABELS:
        return raw
    if cancelled:
        return TaskWorkflowStatus.CANCELLED.value
    if completed:
        return TaskWorkflowStatus.DONE.value
    return TASK_WORKFLOW_DEFAULT


def normalize_task_priority(priority: str | None) -> str:
    raw = (priority or "").strip()
    if raw in TASK_PRIORITY_LABELS:
        return raw
    return TASK_PRIORITY_DEFAULT


def normalize_manager_task_kind(kind: str | None) -> str:
    if not kind:
        return MANAGER_TASK_KIND_DEFAULT
    try:
        return ManagerTaskKind(kind).value
    except ValueError:
        return MANAGER_TASK_KIND_DEFAULT


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(50), default=UserRole.MANAGER)
    supervisor_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id"),
        nullable=True,
        index=True,
    )
    work_scope: Mapped[str] = mapped_column(String(20), default="stand", server_default="stand")
    nav_grants: Mapped[str] = mapped_column(String(200), default="", server_default="")

    supervisor: Mapped[Optional["User"]] = relationship(
        remote_side="User.id",
        foreign_keys=[supervisor_id],
    )
    clients: Mapped[list["Client"]] = relationship(back_populates="manager")
    visits: Mapped[list["Visit"]] = relationship(back_populates="manager")
    sales: Mapped[list["Sale"]] = relationship(back_populates="manager")
    reserves: Mapped[list["Reserve"]] = relationship(
        back_populates="manager",
        foreign_keys="Reserve.manager_id",
    )
    tasks: Mapped[list["Task"]] = relationship(
        back_populates="assignee",
        foreign_keys="Task.assignee_id",
    )
    regions: Mapped[list["ManagerRegion"]] = relationship(back_populates="manager")


class ManagerRegion(Base):
    __tablename__ = "manager_regions"
    __table_args__ = (UniqueConstraint("manager_id", "name", name="uq_manager_region"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    manager_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))

    manager: Mapped["User"] = relationship(back_populates="regions")
    clients: Mapped[list["Client"]] = relationship(back_populates="region")


class Stand(Base):
    __tablename__ = "stands"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(150), unique=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(default=0)

    client_links: Mapped[list["ClientStand"]] = relationship(back_populates="stand")
    collections: Mapped[list["Collection"]] = relationship(back_populates="stand")


class Client(Base):
    __tablename__ = "clients"

    id: Mapped[int] = mapped_column(primary_key=True)
    manager_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    region_id: Mapped[int] = mapped_column(ForeignKey("manager_regions.id"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    legal_name: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    address: Mapped[str] = mapped_column(String(500))
    city: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    photo_url: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    contacts: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_potential: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    is_pvc: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")

    manager: Mapped["User"] = relationship(back_populates="clients")
    region: Mapped["ManagerRegion"] = relationship(back_populates="clients")
    visits: Mapped[list["Visit"]] = relationship(
        back_populates="client",
        passive_deletes=True,
    )
    stand_links: Mapped[list["ClientStand"]] = relationship(
        back_populates="client",
        cascade="all, delete-orphan",
    )
    swatch_links: Mapped[list["ClientSwatch"]] = relationship(
        back_populates="client",
        cascade="all, delete-orphan",
    )
    sales: Mapped[list["Sale"]] = relationship(
        back_populates="client",
        passive_deletes=True,
    )


class Brand(Base):
    __tablename__ = "brands"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(150), unique=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(default=0)
    for_swatch: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true"
    )

    sales: Mapped[list["Sale"]] = relationship(back_populates="brand")
    swatch_links: Mapped[list["ClientSwatch"]] = relationship(back_populates="brand")
    collection: Mapped[Optional["Collection"]] = relationship(
        back_populates="brand",
        uselist=False,
    )


class Collection(Base):
    """Колекція зразків на стенді. У продажах замінює колишню торгову марку."""

    __tablename__ = "collections"
    __table_args__ = (UniqueConstraint("brand_id", name="uq_collection_brand"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    stand_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("stands.id"),
        nullable=True,
        index=True,
    )
    brand_id: Mapped[int] = mapped_column(ForeignKey("brands.id"), index=True)
    name: Mapped[str] = mapped_column(String(150))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(default=0)

    stand: Mapped[Optional["Stand"]] = relationship(back_populates="collections")
    brand: Mapped["Brand"] = relationship(back_populates="collection")
    articles: Mapped[list["Article"]] = relationship(
        back_populates="collection",
        order_by="Article.sort_order, Article.code",
    )


class Article(Base):
    """Артикул усередині колекції."""

    __tablename__ = "articles"
    __table_args__ = (
        UniqueConstraint("collection_id", "code", name="uq_article_collection_code"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    collection_id: Mapped[int] = mapped_column(ForeignKey("collections.id"), index=True)
    code: Mapped[str] = mapped_column(String(120))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(default=0)

    collection: Mapped["Collection"] = relationship(back_populates="articles")
    sales: Mapped[list["Sale"]] = relationship(back_populates="article")
    reserves: Mapped[list["Reserve"]] = relationship(back_populates="article")


class Sale(Base):
    __tablename__ = "sales"

    id: Mapped[int] = mapped_column(primary_key=True)
    manager_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id"), index=True)
    brand_id: Mapped[int] = mapped_column(ForeignKey("brands.id"), index=True)
    article_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("articles.id"),
        nullable=True,
        index=True,
    )
    quantity: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    sold_at: Mapped[date] = mapped_column(Date, index=True)
    from_swatch: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    manager: Mapped["User"] = relationship(back_populates="sales")
    client: Mapped["Client"] = relationship(back_populates="sales")
    brand: Mapped["Brand"] = relationship(back_populates="sales")
    article: Mapped[Optional["Article"]] = relationship(back_populates="sales")


class Reserve(Base):
    __tablename__ = "reserves"

    id: Mapped[int] = mapped_column(primary_key=True)
    manager_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created_by_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id"),
        nullable=True,
        index=True,
    )
    region_id: Mapped[int] = mapped_column(ForeignKey("manager_regions.id"), index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id"), index=True)

    material: Mapped[str] = mapped_column(Text)
    article_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("articles.id"),
        nullable=True,
        index=True,
    )
    quantity: Mapped[Decimal] = mapped_column(Numeric(12, 2))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    extended_count: Mapped[int] = mapped_column(default=0)

    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    sold_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    expiry_notified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    manager: Mapped["User"] = relationship(
        back_populates="reserves",
        foreign_keys=[manager_id],
    )
    created_by: Mapped[Optional["User"]] = relationship(foreign_keys=[created_by_id])
    region: Mapped["ManagerRegion"] = relationship()
    client: Mapped["Client"] = relationship()
    article: Mapped[Optional["Article"]] = relationship(back_populates="reserves")


class ManagerSalesPlan(Base):
    __tablename__ = "manager_sales_plans"
    __table_args__ = (
        UniqueConstraint("manager_id", "year", "month", name="uq_manager_sales_plan_period"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    manager_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    year: Mapped[int] = mapped_column(index=True)
    month: Mapped[int] = mapped_column(index=True)
    target_sqm: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    created_by_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )

    manager: Mapped["User"] = relationship(foreign_keys=[manager_id])
    created_by: Mapped[Optional["User"]] = relationship(foreign_keys=[created_by_id])


class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    assignee_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    client_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("clients.id"),
        nullable=True,
        index=True,
    )

    title: Mapped[str] = mapped_column(String(300))
    comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    kind: Mapped[str] = mapped_column(
        String(32),
        default=MANAGER_TASK_KIND_DEFAULT,
        server_default=MANAGER_TASK_KIND_DEFAULT,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(20),
        default=TASK_WORKFLOW_DEFAULT,
        server_default=TASK_WORKFLOW_DEFAULT,
        index=True,
    )
    priority: Mapped[str] = mapped_column(
        String(20),
        default=TASK_PRIORITY_DEFAULT,
        server_default=TASK_PRIORITY_DEFAULT,
        index=True,
    )

    deadline: Mapped[Optional[date]] = mapped_column(Date, index=True, nullable=True)
    due_time: Mapped[Optional[str]] = mapped_column(String(5), nullable=True)
    weekday: Mapped[Optional[int]] = mapped_column(nullable=True)  # 0=Mon ... 6=Sun
    add_to_calendar: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    reminder_sent_on: Mapped[Optional[date]] = mapped_column(Date, nullable=True)

    assignee: Mapped["User"] = relationship(
        back_populates="tasks",
        foreign_keys=[assignee_id],
    )
    created_by: Mapped["User"] = relationship(foreign_keys=[created_by_id])
    client: Mapped[Optional["Client"]] = relationship()
    checklist_items: Mapped[list["TaskChecklistItem"]] = relationship(
        back_populates="task",
        cascade="all, delete-orphan",
        order_by="TaskChecklistItem.sort_order",
    )
    comments: Mapped[list["TaskComment"]] = relationship(
        back_populates="task",
        cascade="all, delete-orphan",
        order_by="TaskComment.created_at",
    )


class TaskChecklistItem(Base):
    __tablename__ = "task_checklist_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(300))
    is_done: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    sort_order: Mapped[int] = mapped_column(default=0)

    task: Mapped["Task"] = relationship(back_populates="checklist_items")


class TaskComment(Base):
    __tablename__ = "task_comments"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    task: Mapped["Task"] = relationship(back_populates="comments")
    author: Mapped["User"] = relationship()


class TaskWeekNote(Base):
    __tablename__ = "task_week_notes"
    __table_args__ = (UniqueConstraint("manager_id", "week_start", name="uq_task_week_note"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    manager_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    week_start: Mapped[date] = mapped_column(Date, index=True)
    body: Mapped[str] = mapped_column(Text, default="", server_default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


class ClientStand(Base):
    __tablename__ = "client_stands"
    __table_args__ = (UniqueConstraint("client_id", "stand_id", name="uq_client_stand"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id"), index=True)
    stand_id: Mapped[int] = mapped_column(ForeignKey("stands.id"), index=True)
    quantity: Mapped[int] = mapped_column(default=1)

    client: Mapped["Client"] = relationship(back_populates="stand_links")
    stand: Mapped["Stand"] = relationship(back_populates="client_links")


class ClientSwatch(Base):
    __tablename__ = "client_swatches"
    __table_args__ = (UniqueConstraint("client_id", "brand_id", name="uq_client_swatch"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id"), index=True)
    brand_id: Mapped[int] = mapped_column(ForeignKey("brands.id"), index=True)

    client: Mapped["Client"] = relationship(back_populates="swatch_links")
    brand: Mapped["Brand"] = relationship(back_populates="swatch_links")


class ManagerStandStock(Base):
    __tablename__ = "manager_stand_stock"
    __table_args__ = (
        UniqueConstraint("manager_id", "stand_id", name="uq_manager_stand_stock"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    manager_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    stand_id: Mapped[int] = mapped_column(ForeignKey("stands.id"), index=True)
    quantity: Mapped[int] = mapped_column(default=0)

    manager: Mapped["User"] = relationship(foreign_keys=[manager_id])
    stand: Mapped["Stand"] = relationship()


class CentralStandStock(Base):
    __tablename__ = "central_stand_stock"

    id: Mapped[int] = mapped_column(primary_key=True)
    stand_id: Mapped[int] = mapped_column(
        ForeignKey("stands.id"),
        unique=True,
        index=True,
    )
    quantity: Mapped[int] = mapped_column(default=0)

    stand: Mapped["Stand"] = relationship()


class ManagerCentralAllocation(Base):
    __tablename__ = "manager_central_allocation"
    __table_args__ = (
        UniqueConstraint("manager_id", "stand_id", name="uq_manager_central_allocation"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    manager_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    stand_id: Mapped[int] = mapped_column(ForeignKey("stands.id"), index=True)
    quantity: Mapped[int] = mapped_column(default=0)

    manager: Mapped["User"] = relationship(foreign_keys=[manager_id])
    stand: Mapped["Stand"] = relationship()


class StandTransferOperation(str, Enum):
    MOVE = "move"
    WRITE_OFF = "write_off"
    ALLOCATE = "allocate"
    TO_WAREHOUSE = "to_warehouse"
    FROM_WAREHOUSE = "from_warehouse"
    CENTRAL_SET = "central_set"
    ALLOCATE_CENTRAL = "allocate_central"
    CENTRAL_TO_REGIONAL = "central_to_regional"


STAND_TRANSFER_OPERATION_LABELS: dict[str, str] = {
    StandTransferOperation.MOVE.value: "Переміщення",
    StandTransferOperation.WRITE_OFF.value: "Списання",
    StandTransferOperation.ALLOCATE.value: "Виділення на склад",
    StandTransferOperation.TO_WAREHOUSE.value: "На регіональний склад",
    StandTransferOperation.FROM_WAREHOUSE.value: "Зі регіонального складу",
    StandTransferOperation.CENTRAL_SET.value: "Загальна кількість (центр)",
    StandTransferOperation.ALLOCATE_CENTRAL.value: "Розподіл на центральний (менеджер)",
    StandTransferOperation.CENTRAL_TO_REGIONAL.value: "Центральний → регіональний",
}

CENTRAL_WAREHOUSE_LABEL = "Центральний склад"
MANAGER_CENTRAL_LABEL = "Центральний склад менеджера"
WAREHOUSE_LOCATION_LABEL = "Регіональний склад"
ALLOCATE_SOURCE_LABEL = "Виділення керівником"


class StandTransfer(Base):
    __tablename__ = "stand_transfers"

    id: Mapped[int] = mapped_column(primary_key=True)
    manager_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    from_client_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("clients.id"),
        index=True,
        nullable=True,
    )
    to_client_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("clients.id"),
        index=True,
        nullable=True,
    )
    stand_id: Mapped[int] = mapped_column(ForeignKey("stands.id"), index=True)
    quantity: Mapped[int] = mapped_column(default=1)
    operation: Mapped[str] = mapped_column(
        String(20),
        default=StandTransferOperation.MOVE.value,
        server_default=StandTransferOperation.MOVE.value,
    )
    to_was_new: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    manager: Mapped["User"] = relationship(foreign_keys=[manager_id])
    from_client: Mapped[Optional["Client"]] = relationship(foreign_keys=[from_client_id])
    to_client: Mapped["Client"] = relationship(foreign_keys=[to_client_id])
    stand: Mapped["Stand"] = relationship()


class Visit(Base):
    __tablename__ = "visits"

    id: Mapped[int] = mapped_column(primary_key=True)
    manager_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id"), index=True)
    visit_type: Mapped[str] = mapped_column(String(50))
    comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    manager: Mapped["User"] = relationship(back_populates="visits")
    client: Mapped["Client"] = relationship(back_populates="visits")
    tasks: Mapped[list["VisitTask"]] = relationship(
        back_populates="visit",
        cascade="all, delete-orphan",
    )
    photos: Mapped[list["VisitPhoto"]] = relationship(
        back_populates="visit",
        cascade="all, delete-orphan",
    )


class VisitTask(Base):
    __tablename__ = "visit_tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    visit_id: Mapped[int] = mapped_column(ForeignKey("visits.id"), index=True)
    task: Mapped[str] = mapped_column(String(50))

    visit: Mapped["Visit"] = relationship(back_populates="tasks")


class VisitTaskType(Base):
    __tablename__ = "visit_task_types"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(50), unique=True)
    label: Mapped[str] = mapped_column(String(200))
    sort_order: Mapped[int] = mapped_column(default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class CompareClientCategoryRule(Base):
    __tablename__ = "compare_client_category_rules"

    period_kind: Mapped[str] = mapped_column(String(20), primary_key=True)
    category: Mapped[str] = mapped_column(String(1), primary_key=True)
    min_quantity: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    max_quantity: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 2), nullable=True)


class VisitPhoto(Base):
    __tablename__ = "visit_photos"

    id: Mapped[int] = mapped_column(primary_key=True)
    visit_id: Mapped[int] = mapped_column(ForeignKey("visits.id"), index=True)
    photo_url: Mapped[str] = mapped_column(String(1000))

    visit: Mapped["Visit"] = relationship(back_populates="photos")


class ModularStockItem(Base):
    """Залишки модульних покриттів (імпорт з Excel)."""

    __tablename__ = "modular_stock_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    article_normalized: Mapped[str] = mapped_column(String(120), index=True)
    article_display: Mapped[str] = mapped_column(String(120))
    product_name: Mapped[str] = mapped_column(String(500))
    stock_pcs: Mapped[Decimal] = mapped_column(Numeric(14, 3), default=0)
    stock_sqm: Mapped[Decimal] = mapped_column(Numeric(14, 3), default=0)
    reserve_pcs: Mapped[Decimal] = mapped_column(Numeric(14, 3), default=0)
    reserve_sqm: Mapped[Decimal] = mapped_column(Numeric(14, 3), default=0)


class ModularStockMeta(Base):
    """Метадані останнього імпорту залишків (один рядок id=1)."""

    __tablename__ = "modular_stock_meta"

    id: Mapped[int] = mapped_column(primary_key=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    updated_by_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id"),
        nullable=True,
    )

    updated_by: Mapped[Optional["User"]] = relationship()
