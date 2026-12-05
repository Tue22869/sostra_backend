from collections import Counter, defaultdict
from datetime import timedelta

from django.db.models import F
from django.http import HttpResponse
from django.utils import timezone
from openpyxl import Workbook

from dispatch.models import Duty, DutyPoint
from myapp.excel import adjust_col_width, style_header


def _count_duty_days(intervals):
    """Число уникальных дней в объединении включительных интервалов."""
    days = 0
    counted_through = None
    for first, last in sorted(intervals):
        if counted_through is None or counted_through < first:
            days += (last - first).days + 1
        elif last > counted_through:
            days += (last - counted_through).days
        else:
            continue
        counted_through = last
    return days


def get_duty_report_rows(start_date, end_date):
    points_by_role = defaultdict(list)
    for point in DutyPoint.objects.all():
        for role_id in {point.level_1_role_id, point.level_2_role_id, point.level_3_role_id} - {None}:
            points_by_role[role_id].append(point)

    duties = Duty.objects.filter(
        start_datetime__date__lte=end_date,
        end_datetime__date__gte=start_date,
        end_datetime__gt=F('start_datetime'),
    ).select_related('user').only(
        'role_id', 'start_datetime', 'end_datetime', 'user__username', 'user__first_name', 'user__last_name',
    )
    intervals = defaultdict(list)
    for duty in duties.iterator():
        first = timezone.localdate(duty.start_datetime)
        last = timezone.localdate(duty.end_datetime)
        # Ночная смена и многодневное дежурство заканчиваются утром дня сдачи.
        if last > first:
            last -= timedelta(days=1)
        first, last = max(first, start_date), min(last, end_date)
        if first <= last:
            for point in points_by_role.get(duty.role_id, (None,)):
                intervals[duty.user, point].append((first, last))

    employees = {user for user, point in intervals}
    name_counts = Counter(user.display_name for user in employees)
    rows = []
    for (user, point), periods in intervals.items():
        name = user.display_name
        if name_counts[name] > 1:
            name = f'{name} ({user.username})'
        rows.append((name, point.name if point else 'Система не назначена', _count_duty_days(periods)))
    return sorted(rows)


def export_duty_report(start_date, end_date):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Табель дежурств'
    sheet.append([f'Период с {start_date:%d.%m.%Y} по {end_date:%d.%m.%Y}'])
    sheet.append(['ФИО сотрудника', 'Система дежурств', 'Количество дежурств (дней)'])
    for cell in sheet[2]:
        style_header(cell)

    for row_number, (name, point_name, days) in enumerate(get_duty_report_rows(start_date, end_date), start=3):
        sheet.append([name, point_name, days])
        # Имена сотрудников и систем всегда должны оставаться текстом в Excel.
        sheet.cell(row_number, 1).data_type = 's'
        sheet.cell(row_number, 2).data_type = 's'

    adjust_col_width(sheet)
    sheet.freeze_panes = 'A3'
    sheet.auto_filter.ref = f'A2:C{sheet.max_row}'
    sheet.print_title_rows = '1:2'
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="duty_report_{start_date}_{end_date}.xlsx"'
    workbook.save(response)
    return response
