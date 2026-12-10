"""Картки розділів для головної сторінки панелі."""

from __future__ import annotations

from dataclasses import dataclass

from web.auth import WebUser
from web.roles import (
    can_view_stand_warehouse,
    nav_allowed,
    show_pvc_clients_nav,
    show_stand_clients_nav,
)


@dataclass(frozen=True)
class HomeSection:
    slug: str
    title: str
    description: str
    href: str
    tone: str


def build_home_sections(user: WebUser) -> list[HomeSection]:
    sections: list[HomeSection] = []

    if nav_allowed(user, "analytics"):
        sections.append(
            HomeSection(
                slug="analytics",
                title="Аналітика",
                description="Продажі, стенди та порівняльні звіти по періодах.",
                href="/analytics?section=sales",
                tone="violet",
            )
        )
    if show_stand_clients_nav(user):
        sections.append(
            HomeSection(
                slug="clients",
                title="Клієнти",
                description="База торгових точок, стенди, свотчі та історія продажів.",
                href="/clients",
                tone="sky",
            )
        )
    if show_pvc_clients_nav(user):
        sections.append(
            HomeSection(
                slug="pvc",
                title="Клієнти ПВХ",
                description="Окрема база клієнтів із покриттями ПВХ.",
                href="/clients/pvc",
                tone="teal",
            )
        )
    if nav_allowed(user, "visits"):
        sections.append(
            HomeSection(
                slug="visits",
                title="Візити",
                description="Журнал візитів менеджерів, фільтри та PDF-звіти.",
                href="/visits",
                tone="indigo",
            )
        )
    if can_view_stand_warehouse(user):
        sections.append(
            HomeSection(
                slug="warehouse",
                title="Склад стендів",
                description="Залишки на складі та операції з переміщенням.",
                href="/stands/warehouse",
                tone="amber",
            )
        )
    if nav_allowed(user, "reserves"):
        sections.append(
            HomeSection(
                slug="reserves",
                title="Резерви",
                description="Резервування покриттів під клієнтів і менеджерів.",
                href="/reserves",
                tone="rose",
            )
        )
    if nav_allowed(user, "tasks"):
        sections.append(
            HomeSection(
                slug="tasks",
                title="Задачі",
                description="Плани та контроль виконання завдань команди.",
                href="/tasks",
                tone="emerald",
            )
        )
    if user.is_admin:
        sections.append(
            HomeSection(
                slug="settings",
                title="Налаштування",
                description="Пороги аналітики, стенди, бренди та типи візитів.",
                href="/admin/settings",
                tone="slate",
            )
        )
        sections.append(
            HomeSection(
                slug="users",
                title="Користувачі",
                description="Ролі, доступ до розділів і облікові записи.",
                href="/admin/users",
                tone="slate",
            )
        )
    return sections