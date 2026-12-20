from collections import Counter, defaultdict
from datetime import datetime, time, timedelta

from django.db.models import F
from django.http import HttpResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment

from dispatch.models import Duty, DutyPoint
from myapp.excel import adjust_col_width, style_header


def _merge_role_intervals(intervals):
    """Объединяем пересечения только в пределах одной роли сотрудника."""
    ordered = iter(sorted(intervals))
    first, last = next(ordered)
    for start, end in ordered:
        if start > last:
            yield first, last
            first = start
        last = max(last, end)
    yield first, last


def _format_dates(intervals):
    return ', '.join(
        f'{first:%d.%m.%Y}' if first == last else f'{first:%d.%m.%Y}–{last:%d.%m.%Y}'
        for first, last in sorted(intervals)
    )


def get_duty_report_rows(start_date, end_date):
    points_by_role = defaultdict(list)
    for point in DutyPoint.objects.all():
        for role_id in {point.level_1_role_id, point.level_2_role_id, point.level_3_role_id} - {None}:
            points_by_role[role_id].append(point)

    period_start = timezone.make_aware(datetime.combine(start_date, time(17, 30)))
    period_end = timezone.make_aware(datetime.combine(end_date + timedelta(days=1), time(8, 30)))
    duties = Duty.objects.filter(
        start_datetime__lt=period_end,
        end_datetime__gt=period_start,
    ).filter(end_datetime__gt=F('start_datetime')).select_related('user').only(
        'role_id', 'start_datetime', 'end_datetime', 'user__username', 'user__first_name', 'user__last_name',
    )
    by_role = defaultdict(list)
    for duty in duties.iterator():
        first = timezone.localdate(duty.start_datetime)
        local_end = timezone.localtime(duty.end_datetime)
        last = local_end.date()
        # Утро сдачи относится к предыдущей ночи, включая короткие утренние подмены.
        if last > first:
            last -= timedelta(days=1)
        elif local_end.time() <= time(8, 30):
            first = last = first - timedelta(days=1)
        first, last = max(first, start_date), min(last, end_date)
        if first <= last:
            by_role[duty.user, duty.role_id].append((first, last))

    intervals = defaultdict(list)
    for (user, role_id), periods in by_role.items():
        merged = list(_merge_role_intervals(periods))
        for point in points_by_role.get(role_id, (None,)):
            intervals[user, point].extend(merged)

    employees = {user for user, _ in intervals}
    name_counts = Counter(user.display_name for user in employees)
    rows = []
    for (user, point), periods in intervals.items():
        name = user.display_name
        if name_counts[name] > 1:
            name = f'{name} ({user.username})'
        count = sum((last - first).days + 1 for first, last in periods)
        dates = '' if point else _format_dates(periods)
        rows.append((name, point.name if point else 'Система не назначена', count, dates))
    return sorted(rows)


def export_duty_report(start_date, end_date):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Табель дежурств'
    sheet.append([f'Период с {start_date:%d.%m.%Y} по {end_date:%d.%m.%Y}'])
    sheet.append(['ФИО сотрудника', 'Система дежурств', 'Количество дежурств', 'Даты дежурств вне графика'])
    for cell in sheet[2]:
        style_header(cell)

    for row_number, row in enumerate(get_duty_report_rows(start_date, end_date), start=3):
        sheet.append(row)
        # Имена сотрудников и систем всегда должны оставаться текстом в Excel.
        sheet.cell(row_number, 1).data_type = 's'
        sheet.cell(row_number, 2).data_type = 's'
        sheet.cell(row_number, 3).alignment = Alignment(horizontal='center')
        sheet.cell(row_number, 4).alignment = Alignment(wrap_text=True)

    adjust_col_width(sheet)
    sheet.column_dimensions['D'].width = 38
    sheet.freeze_panes = 'A3'
    sheet.auto_filter.ref = f'A2:D{sheet.max_row}'
    sheet.print_title_rows = '1:2'
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.page_setup.orientation = 'landscape'
    response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="duty_report_{start_date}_{end_date}.xlsx"'
    workbook.save(response)
    return response
