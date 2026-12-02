"""Report generation utilities – PDF (ReportLab) and Excel (openpyxl)."""
import io
from datetime import datetime, time
from decimal import Decimal

from django.db.models import Q, Sum
from django.utils import timezone

from filters.models import Filter
from maintenance.models import Maintenance, MaintenanceStatus
from monitoring.models import Pump, StatusChoices, WaterProduction, WaterQuality, WaterTank
from notifications.models import Notification, AlertSeverity
from solar.models import Battery, SolarEnergyLog, SolarSystem


def gather_report_data(start_date, end_date):
    """Aggregate report data from the Django database for the selected period."""
    start = timezone.make_aware(datetime.combine(start_date, time.min))
    end = timezone.make_aware(datetime.combine(end_date, time.max))
    water_quality = list(
        WaterQuality.objects.filter(recorded_at__range=(start, end)).order_by('recorded_at')
    )
    production = list(WaterProduction.objects.filter(date__range=(start_date, end_date)))
    solar = list(
        SolarSystem.objects.filter(recorded_at__range=(start, end)).order_by('recorded_at')
    )
    energy_logs = SolarEnergyLog.objects.filter(date__range=(start_date, end_date))
    maintenance = list(Maintenance.objects.filter(
        Q(scheduled_date__range=(start_date, end_date))
        | Q(completed_date__range=(start_date, end_date))
    ).distinct())
    alerts = list(Notification.objects.filter(created_at__range=(start, end)))

    def average(records, field):
        values = [getattr(record, field) for record in records if getattr(record, field) is not None]
        return sum(values, Decimal('0')) / len(values) if values else None

    production_total = sum(
        (record.daily_production_liters for record in production), Decimal('0')
    )
    energy_total = energy_logs.aggregate(total=Sum('energy_generated_kwh'))['total'] or Decimal('0')
    completed_maintenance = sum(
        record.status == MaintenanceStatus.COMPLETED for record in maintenance
    )

    return {
        'start_date': start_date,
        'end_date': end_date,
        'generated_at': timezone.now(),
        'water_quality': {
            'count': len(water_quality),
            'avg_ph': average(water_quality, 'ph'),
            'avg_tds': average(water_quality, 'tds'),
            'avg_turbidity': average(water_quality, 'turbidity'),
            'avg_temperature': average(water_quality, 'temperature'),
            'critical': sum(record.status == StatusChoices.CRITICAL for record in water_quality),
            'warning': sum(record.status == StatusChoices.WARNING for record in water_quality),
            'records': water_quality,
        },
        'production': {
            'total_liters': production_total,
            'avg_daily': production_total / len(production) if production else Decimal('0'),
            'days': len(production),
            'records': production,
        },
        'solar': {
            'avg_power': average(solar, 'power_output') or Decimal('0'),
            'readings': len(solar),
            'energy_kwh': energy_total,
            'records': solar,
        },
        'battery': Battery.objects.filter(last_updated__range=(start, end)).order_by('-last_updated').first(),
        'tank': WaterTank.objects.filter(last_updated__range=(start, end)).order_by('-last_updated').first(),
        'pump': Pump.objects.filter(last_updated__range=(start, end)).order_by('-last_updated').first(),
        'filters': list(Filter.objects.all()),
        'maintenance': {
            'total': len(maintenance),
            'completed': completed_maintenance,
            'pending': len(maintenance) - completed_maintenance,
            'records': maintenance,
        },
        'alerts': {
            'total': len(alerts),
            'critical': sum(alert.severity == AlertSeverity.CRITICAL for alert in alerts),
            'warning': sum(alert.severity == AlertSeverity.WARNING for alert in alerts),
            'records': alerts,
        },
    }


def _fmt(val, digits=2):
    if val is None:
        return 'N/A'
    if isinstance(val, Decimal):
        return f'{float(val):.{digits}f}'
    try:
        return f'{float(val):.{digits}f}'
    except (TypeError, ValueError):
        return str(val)


def generate_pdf(data, title):
    """Return PDF bytes for the report."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.platypus import (
        SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable,
        LongTable,
    )

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=A4,
        rightMargin=1.5 * cm, leftMargin=1.5 * cm,
        topMargin=1.5 * cm, bottomMargin=1.5 * cm,
    )
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(
        name='AquaTitle', parent=styles['Heading1'],
        textColor=colors.HexColor('#0a4d68'), fontSize=18, spaceAfter=6,
    ))
    styles.add(ParagraphStyle(
        name='AquaHead', parent=styles['Heading2'],
        textColor=colors.HexColor('#088395'), fontSize=13, spaceBefore=12, spaceAfter=6,
    ))

    story = []
    story.append(Paragraph('IP Aqua Tech', styles['AquaTitle']))
    story.append(Paragraph(
        'Solar-Powered Drinking Water Filtration Monitoring System',
        styles['Normal'],
    ))
    story.append(Spacer(1, 6))
    story.append(HRFlowable(width='100%', color=colors.HexColor('#05bfdb'), thickness=2))
    story.append(Spacer(1, 8))
    story.append(Paragraph(title, styles['Heading2']))
    story.append(Paragraph(
        f'Period: {data["start_date"]} to {data["end_date"]}<br/>'
        f'Generated: {data["generated_at"]:%Y-%m-%d %H:%M}',
        styles['Normal'],
    ))
    story.append(Spacer(1, 12))

    def append_detail_table(heading, headers, rows, col_widths):
        story.append(Paragraph(heading, styles['AquaHead']))
        if not rows:
            story.append(Paragraph('No records for the selected dates.', styles['Normal']))
            return
        detail_table = LongTable(
            [headers] + rows,
            colWidths=col_widths,
            repeatRows=1,
        )
        detail_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0a4d68')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('GRID', (0, 0), (-1, -1), 0.4, colors.grey),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#e8f7fa')]),
            ('FONTSIZE', (0, 0), (-1, -1), 7),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('PADDING', (0, 0), (-1, -1), 4),
        ]))
        story.append(detail_table)

    # Water Quality
    wq = data['water_quality']
    story.append(Paragraph('Water Quality Summary', styles['AquaHead']))
    wq_table = Table([
        ['Metric', 'Value'],
        ['Readings', str(wq['count'])],
        ['Avg pH', _fmt(wq['avg_ph'])],
        ['Avg TDS (ppm)', _fmt(wq['avg_tds'])],
        ['Avg Turbidity (NTU)', _fmt(wq['avg_turbidity'])],
        ['Avg Temperature (°C)', _fmt(wq['avg_temperature'])],
        ['Critical Readings', str(wq['critical'])],
        ['Warning Readings', str(wq['warning'])],
    ], colWidths=[10 * cm, 6 * cm])
    wq_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0a4d68')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#e8f7fa')]),
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('PADDING', (0, 0), (-1, -1), 6),
    ]))
    story.append(wq_table)
    append_detail_table(
        'Water Quality Records',
        ['Date/Time', 'pH', 'TDS', 'Turbidity', 'Temp', 'Flow', 'Pressure', 'Level', 'Status'],
        [
            [
                timezone.localtime(record.recorded_at).strftime('%Y-%m-%d %H:%M'),
                _fmt(record.ph),
                _fmt(record.tds),
                _fmt(record.turbidity),
                _fmt(record.temperature),
                _fmt(record.flow_rate),
                _fmt(record.water_pressure),
                _fmt(record.water_level),
                str(record.status),
            ]
            for record in wq['records']
        ],
        [3.0 * cm, 1.3 * cm, 1.5 * cm, 1.6 * cm, 1.3 * cm, 1.3 * cm, 1.5 * cm, 1.3 * cm, 1.6 * cm],
    )

    # Production
    prod = data['production']
    story.append(Paragraph('Water Production', styles['AquaHead']))
    prod_table = Table([
        ['Metric', 'Value'],
        ['Total Produced (L)', _fmt(prod['total_liters'])],
        ['Average Daily (L)', _fmt(prod['avg_daily'])],
        ['Days Recorded', str(prod['days'])],
    ], colWidths=[10 * cm, 6 * cm])
    prod_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0a4d68')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#e8f7fa')]),
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('PADDING', (0, 0), (-1, -1), 6),
    ]))
    story.append(prod_table)
    append_detail_table(
        'Daily Production Records',
        ['Date', 'Produced (L)', 'Target (L)'],
        [
            [
                record.date.isoformat(),
                _fmt(record.daily_production_liters),
                _fmt(record.target_liters),
            ]
            for record in prod['records']
        ],
        [5 * cm, 5 * cm, 5 * cm],
    )

    # Solar
    sol = data['solar']
    story.append(Paragraph('Solar Energy', styles['AquaHead']))
    sol_table = Table([
        ['Metric', 'Value'],
        ['Avg Power Output (W)', _fmt(sol['avg_power'])],
        ['Readings', str(sol['readings'])],
        ['Energy Generated (kWh)', _fmt(sol['energy_kwh'], 3)],
    ], colWidths=[10 * cm, 6 * cm])
    sol_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0a4d68')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#e8f7fa')]),
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('PADDING', (0, 0), (-1, -1), 6),
    ]))
    story.append(sol_table)
    append_detail_table(
        'Solar Reading Records',
        ['Date/Time', 'Voltage (V)', 'Current (A)', 'Power (W)', 'Consumption (W)', 'Status'],
        [
            [
                timezone.localtime(record.recorded_at).strftime('%Y-%m-%d %H:%M'),
                _fmt(record.panel_voltage),
                _fmt(record.panel_current),
                _fmt(record.power_output),
                _fmt(record.power_consumption),
                str(record.status),
            ]
            for record in sol['records']
        ],
        [3.2 * cm, 2.4 * cm, 2.4 * cm, 2.6 * cm, 2.8 * cm, 2.4 * cm],
    )

    # Maintenance & Alerts
    maint = data['maintenance']
    alerts = data['alerts']
    story.append(Paragraph('Maintenance & Alerts', styles['AquaHead']))
    ma_table = Table([
        ['Metric', 'Value'],
        ['Maintenance Tasks', str(maint['total'])],
        ['Completed', str(maint['completed'])],
        ['Pending', str(maint['pending'])],
        ['Total Alerts', str(alerts['total'])],
        ['Critical Alerts', str(alerts['critical'])],
        ['Warning Alerts', str(alerts['warning'])],
    ], colWidths=[10 * cm, 6 * cm])
    ma_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0a4d68')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#e8f7fa')]),
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('PADDING', (0, 0), (-1, -1), 6),
    ]))
    story.append(ma_table)

    story.append(Spacer(1, 20))
    story.append(Paragraph(
        '— End of Report — IP Aqua Tech Monitoring System —',
        styles['Normal'],
    ))

    doc.build(story)
    buffer.seek(0)
    return buffer.getvalue()


def generate_excel(data, title):
    """Return Excel (xlsx) bytes for the report."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, Fill, PatternFill, Alignment, Border, Side

    wb = Workbook()

    header_fill = PatternFill('solid', fgColor='0A4D68')
    header_font = Font(bold=True, color='FFFFFF')
    aqua_fill = PatternFill('solid', fgColor='E8F7FA')
    thin = Border(
        left=Side(style='thin', color='CCCCCC'),
        right=Side(style='thin', color='CCCCCC'),
        top=Side(style='thin', color='CCCCCC'),
        bottom=Side(style='thin', color='CCCCCC'),
    )

    # Summary sheet
    ws = wb.active
    ws.title = 'Summary'
    ws['A1'] = 'IP Aqua Tech'
    ws['A1'].font = Font(bold=True, size=16, color='0A4D68')
    ws['A2'] = title
    ws['A3'] = f'Period: {data["start_date"]} to {data["end_date"]}'
    ws['A4'] = f'Generated: {data["generated_at"]:%Y-%m-%d %H:%M}'

    rows = [
        ('', ''),
        ('WATER QUALITY', ''),
        ('Readings', data['water_quality']['count']),
        ('Avg pH', _fmt(data['water_quality']['avg_ph'])),
        ('Avg TDS', _fmt(data['water_quality']['avg_tds'])),
        ('Avg Turbidity', _fmt(data['water_quality']['avg_turbidity'])),
        ('Avg Temperature', _fmt(data['water_quality']['avg_temperature'])),
        ('Critical', data['water_quality']['critical']),
        ('Warning', data['water_quality']['warning']),
        ('', ''),
        ('PRODUCTION', ''),
        ('Total Liters', _fmt(data['production']['total_liters'])),
        ('Avg Daily', _fmt(data['production']['avg_daily'])),
        ('Days', data['production']['days']),
        ('', ''),
        ('SOLAR', ''),
        ('Avg Power (W)', _fmt(data['solar']['avg_power'])),
        ('Energy (kWh)', _fmt(data['solar']['energy_kwh'], 3)),
        ('', ''),
        ('MAINTENANCE', ''),
        ('Total Tasks', data['maintenance']['total']),
        ('Completed', data['maintenance']['completed']),
        ('Pending', data['maintenance']['pending']),
        ('', ''),
        ('ALERTS', ''),
        ('Total', data['alerts']['total']),
        ('Critical', data['alerts']['critical']),
        ('Warning', data['alerts']['warning']),
    ]
    for i, (k, v) in enumerate(rows, start=6):
        ws.cell(row=i, column=1, value=k)
        ws.cell(row=i, column=2, value=v)
        if k and v == '':
            ws.cell(row=i, column=1).font = Font(bold=True, color='088395')

    ws.column_dimensions['A'].width = 22
    ws.column_dimensions['B'].width = 18

    # Production detail
    ws2 = wb.create_sheet('Production')
    headers = ['Date', 'Daily Production (L)', 'Target (L)', 'Notes']
    for col, h in enumerate(headers, 1):
        cell = ws2.cell(row=1, column=col, value=h)
        cell.fill = header_fill
        cell.font = header_font
    for row_i, rec in enumerate(data['production']['records'], 2):
        ws2.cell(row=row_i, column=1, value=str(rec.date))
        ws2.cell(row=row_i, column=2, value=float(rec.daily_production_liters))
        ws2.cell(row=row_i, column=3, value=float(rec.target_liters))
        ws2.cell(row=row_i, column=4, value=rec.notes)
    for col in range(1, 5):
        ws2.column_dimensions[chr(64 + col)].width = 20

    # Water quality detail
    ws3 = wb.create_sheet('Water Quality')
    headers = ['Date/Time', 'pH', 'TDS', 'Turbidity', 'Temp', 'Flow', 'Pressure', 'Level', 'Status']
    for col, h in enumerate(headers, 1):
        cell = ws3.cell(row=1, column=col, value=h)
        cell.fill = header_fill
        cell.font = header_font
    for row_i, rec in enumerate(data['water_quality']['records'], 2):
        ws3.cell(
            row=row_i,
            column=1,
            value=timezone.localtime(rec.recorded_at).strftime('%Y-%m-%d %H:%M'),
        )
        ws3.cell(row=row_i, column=2, value=float(rec.ph))
        ws3.cell(row=row_i, column=3, value=float(rec.tds))
        ws3.cell(row=row_i, column=4, value=float(rec.turbidity))
        ws3.cell(row=row_i, column=5, value=float(rec.temperature))
        ws3.cell(row=row_i, column=6, value=float(rec.flow_rate))
        ws3.cell(row=row_i, column=7, value=float(rec.water_pressure))
        ws3.cell(row=row_i, column=8, value=float(rec.water_level))
        ws3.cell(row=row_i, column=9, value=rec.status)

    # Solar detail
    ws4 = wb.create_sheet('Solar')
    headers = [
        'Date/Time', 'Panel Voltage (V)', 'Panel Current (A)', 'Power Output (W)',
        'Power Consumption (W)', 'Status',
    ]
    for col, header in enumerate(headers, 1):
        cell = ws4.cell(row=1, column=col, value=header)
        cell.fill = header_fill
        cell.font = header_font
    for row_i, rec in enumerate(data['solar']['records'], 2):
        ws4.cell(
            row=row_i,
            column=1,
            value=timezone.localtime(rec.recorded_at).strftime('%Y-%m-%d %H:%M'),
        )
        ws4.cell(row=row_i, column=2, value=float(rec.panel_voltage))
        ws4.cell(row=row_i, column=3, value=float(rec.panel_current))
        ws4.cell(row=row_i, column=4, value=float(rec.power_output))
        ws4.cell(row=row_i, column=5, value=float(rec.power_consumption))
        ws4.cell(row=row_i, column=6, value=rec.status)
    for col, width in enumerate((20, 20, 20, 20, 24, 16), 1):
        ws4.column_dimensions[chr(64 + col)].width = width

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer.getvalue()
