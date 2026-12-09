import secrets
import string
import logging
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from io import BytesIO
from zipfile import BadZipFile

from django.http import HttpResponse, JsonResponse
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.models import User
from django.contrib.auth.forms import PasswordChangeForm
from django.core.mail import send_mail
from django.conf import settings
from django.db import transaction
from django.db.models import Count, Q
from django.core.paginator import Paginator
from django.urls import reverse
from django.shortcuts import render, redirect
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.dateparse import parse_date, parse_datetime
from django.contrib.auth.decorators import login_required
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST
from openpyxl import Workbook, load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from .models import TrainInformation, TrainSchedule, TrainDriverInformation, TrainTicket
from django.contrib.auth.decorators import user_passes_test
from django.shortcuts import render, redirect, get_object_or_404
from .models import AdminProfile
from Main_Interface.models import Profile
from openpyxl.utils.datetime import from_excel

logger = logging.getLogger(__name__)


def _parse_excel_travel_date(value, epoch):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        parsed = from_excel(float(value), epoch)
        if isinstance(parsed, datetime):
            return parsed.date()
        if isinstance(parsed, date):
            return parsed
        raise ValueError
    if isinstance(value, str):
        text = value.strip()
        parsed = parse_datetime(text)
        if parsed is not None:
            return parsed.date()
        try:
            return date.fromisoformat(text)
        except ValueError:
            for date_format in (
                "%d/%m/%Y",
                "%d-%m-%Y",
                "%d.%m.%Y",
                "%m/%d/%Y",
                "%Y/%m/%d",
            ):
                try:
                    return datetime.strptime(text, date_format).date()
                except ValueError:
                    continue
    raise ValueError


def _parse_excel_datetime_or_time(value, epoch):
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, time.min)
    if isinstance(value, time):
        return value
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        parsed = from_excel(float(value), epoch)
        if isinstance(parsed, (datetime, time)):
            return parsed
        raise ValueError
    if isinstance(value, str):
        text = value.strip()
        parsed = parse_datetime(text)
        if parsed is not None:
            return parsed
        for time_format in (
            "%H:%M",
            "%H:%M:%S",
            "%H:%M:%S.%f",
            "%I:%M %p",
            "%I:%M:%S %p",
            "%I:%M%p",
            "%I:%M:%S%p",
        ):
            try:
                return datetime.strptime(text, time_format).time()
            except ValueError:
                continue
    raise ValueError


def _make_schedule_datetime_aware(value):
    if settings.USE_TZ and timezone.is_naive(value):
        return timezone.make_aware(value)
    return value



def is_superuser(user):
    return user.is_authenticated and user.is_superuser


#superuser dashboard view
def superuser_dashboard(request):
    if not request.user.is_authenticated:
        return render(request, 'Railway_Admin/superuser_base.html', {
            'login_landing': True,
            'next': reverse('superuser_dashboard'),
        })
    if not request.user.is_superuser:
        if not hasattr(request.user, 'adminprofile'):
            return redirect('superuser_login')
        if not request.user.adminprofile.one_time_password:
            return redirect('admin_password_change')
        return redirect('admin_dashboard')

    profiles = AdminProfile.objects.select_related('user').all()
    return render(request, 'Railway_Admin/superuser_dashboard.html', {'profiles': profiles})


def superuser_login(request):
    if request.method == 'POST':
        login_identifier = (
            request.POST.get('phone_number')
            or request.POST.get('username')
            or ''
        ).strip()
        password = request.POST.get('password')
        profile = AdminProfile.objects.select_related('user').filter(
            phone_number=login_identifier,
        ).first()
        user = (
            profile.user
            if profile
            else User.objects.filter(username=login_identifier, is_superuser=True).first()
        )

        if user and user.check_password(password):
            login(request, user)
            requested_next = request.POST.get('next', '')
            if user.is_superuser:
                redirect_url = (
                    requested_next
                    if url_has_allowed_host_and_scheme(
                        requested_next,
                        allowed_hosts={request.get_host()},
                        require_https=request.is_secure(),
                    )
                    else reverse('superuser_dashboard')
                )
            elif profile.one_time_password:
                redirect_url = reverse('admin_dashboard')
            else:
                redirect_url = reverse('admin_password_change')
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return JsonResponse({'success': True, 'redirect_url': redirect_url})
            return redirect(redirect_url)

        error = 'Invalid credentials or user account.'
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({'success': False, 'error': error})
        return render(request, 'Railway_Admin/superuser_base.html', {
            'error': error,
            'next': request.POST.get('next', ''),
            'open_login': True,
            'login_landing': request.POST.get('next') == reverse('superuser_dashboard'),
        })

    return render(request, 'Railway_Admin/superuser_base.html', {
        'next': request.GET.get('next', ''),
        'open_login': True,
    })


@login_required(login_url='superuser_login')
@never_cache
def admin_password_change(request):
    if request.user.is_superuser or not hasattr(request.user, 'adminprofile'):
        return redirect('admin_dashboard')

    profile = request.user.adminprofile
    if profile.one_time_password:
        return redirect('admin_dashboard')

    if request.method == 'POST':
        form = PasswordChangeForm(request.user, request.POST)
        if form.is_valid():
            form.save()
            profile.one_time_password = True
            profile.save(update_fields=['one_time_password'])
            login(request, request.user)
            return redirect('admin_dashboard')
    else:
        form = PasswordChangeForm(request.user)

    return render(request, 'Railway_Admin/admin_password_change.html', {'form': form})


@user_passes_test(is_superuser, login_url='superuser_login')
def admin_profile_create(request):
    if request.method == 'POST':
        full_name = request.POST.get('full_name')
        email = request.POST.get('email')
        designation = request.POST.get('designation')
        phone_number = request.POST.get('phone_number')

        if AdminProfile.objects.filter(email=email).exists():
            return JsonResponse({'success': False, 'error': 'Email already exists.'})
        if AdminProfile.objects.filter(phone_number=phone_number).exists():
            return JsonResponse({'success': False, 'error': 'Phone number already exists.'})
        if Profile.objects.filter(phone_number=phone_number).exists():
            return JsonResponse({
                'success': False,
                'error': 'Phone number already belongs to a passenger account.',
            })

        temporary_password = ''.join(
            secrets.choice(string.ascii_letters + string.digits)
            for _ in range(12)
        )
        username = f'admin_{secrets.token_hex(16)}'
        while User.objects.filter(username=username).exists():
            username = f'admin_{secrets.token_hex(16)}'

        try:
            with transaction.atomic():
                user = User.objects.create_user(
                    username=username,
                    email=email,
                    password=temporary_password,
                )
                AdminProfile.objects.create(
                    user=user, full_name=full_name, email=email,
                    designation=designation, phone_number=phone_number
                )
                send_mail(
                    'Your Railway Admin Account',
                    (
                        f'Hello {full_name},\n\n'
                        f'Your admin account has been created.\n'
                        f'Login phone number: {phone_number}\n'
                        f'One-time password: {temporary_password}\n\n'
                        'Please log in and change this password immediately.'
                    ),
                    settings.DEFAULT_FROM_EMAIL,
                    [email],
                    fail_silently=False,
                )
        except Exception:
            logger.exception('Admin account creation or notification failed.')
            return JsonResponse({
                'success': False,
                'error': 'Admin profile could not be created or the email could not be sent.',
            }, status=500)

        return JsonResponse({'success': True})

    return JsonResponse({'success': False, 'error': 'Invalid request.'})


@user_passes_test(is_superuser, login_url='superuser_login')
def admin_profile_get(request, pk):
    profile = get_object_or_404(AdminProfile, pk=pk)
    return JsonResponse({
        'id': profile.pk,
        'full_name': profile.full_name,
        'email': profile.email,
        'designation': profile.designation,
        'phone_number': profile.phone_number,
    })


@user_passes_test(is_superuser, login_url='superuser_login')
def admin_profile_edit(request, pk):
    profile = get_object_or_404(AdminProfile, pk=pk)

    if request.method == 'POST':
        password = request.POST.get('password')

        phone_number = request.POST.get('phone_number')
        if Profile.objects.filter(phone_number=phone_number).exists():
            return JsonResponse({
                'success': False,
                'error': 'Phone number already belongs to a passenger account.',
            })

        if password:
            profile.user.set_password(password)
            profile.user.save()

        profile.full_name = request.POST.get('full_name')
        profile.email = request.POST.get('email')
        profile.designation = request.POST.get('designation')
        profile.phone_number = phone_number
        profile.save()

        return JsonResponse({'success': True})

    return JsonResponse({'success': False, 'error': 'Invalid request.'})


@user_passes_test(is_superuser, login_url='superuser_login')
def admin_profile_delete(request, pk):
    profile = get_object_or_404(AdminProfile, pk=pk)
    if request.method == 'POST':
        profile.user.delete()
        return JsonResponse({'success': True})
    return JsonResponse({'success': False, 'error': 'Invalid request.'})


def is_admin(user):
    return user.is_authenticated and hasattr(user, 'adminprofile')


def _admin_dashboard_context(request):
    trains = TrainInformation.objects.order_by('train_number')
    schedules = TrainSchedule.objects.select_related('train').order_by('departure_time', 'pk')
    drivers = TrainDriverInformation.objects.select_related('train').order_by(
        'train__train_number', 'pk'
    )
    driver_search = request.GET.get('driver_search', '').strip()
    driver_list = drivers
    if driver_search:
        driver_list = driver_list.filter(
            Q(driver_name__icontains=driver_search)
            | Q(train__train_name__icontains=driver_search)
            | Q(train__train_number__icontains=driver_search)
            | Q(license_number__icontains=driver_search)
            | Q(contact_number__icontains=driver_search)
        )

    today = timezone.localdate()
    requested_sales_date = request.GET.get('sales_date', '').strip()
    sales_date = parse_date(requested_sales_date) if requested_sales_date else today
    sales_date_error = bool(requested_sales_date and sales_date is None)
    if sales_date is None:
        sales_date = today

    sales_day_start = timezone.make_aware(
        datetime.combine(sales_date, time.min),
        timezone.get_current_timezone(),
    )
    sales_day_end = sales_day_start + timedelta(days=1)
    train_sales = list(
        TrainInformation.objects
        .annotate(
            ticket_count=Count(
                'trainschedule__trainticket',
                filter=Q(
                    trainschedule__trainticket__status='booked',
                    trainschedule__trainticket__booking_time__gte=sales_day_start,
                    trainschedule__trainticket__booking_time__lt=sales_day_end,
                ),
            )
        )
        .values(
            'train_number',
            'train_name',
            'ticket_count',
        )
        .order_by('-ticket_count', 'train_name')
    )
    daily_sales_total = sum(sale['ticket_count'] for sale in train_sales)
    max_train_sales = max(
        (sale['ticket_count'] for sale in train_sales),
        default=0,
    )
    chart_width = max(1000, len(train_sales) * 140 + 120)
    chart_height = 460
    chart_left = 64
    chart_right = chart_width - 36
    chart_top = 30
    chart_bottom = 310
    chart_plot_height = chart_bottom - chart_top
    chart_y_max = max(4, ((max_train_sales + 3) // 4) * 4)
    chart_ticks = []
    for tick_index in range(5):
        value = chart_y_max * tick_index // 4
        y = chart_bottom - chart_plot_height * tick_index / 4
        chart_ticks.append({
            'value': value,
            'y': round(y, 2),
            'label_y': round(y + 4, 2),
        })

    chart_points = []
    for index, sale in enumerate(train_sales):
        x = (
            chart_left + (chart_right - chart_left) * index / (len(train_sales) - 1)
            if len(train_sales) > 1
            else (chart_left + chart_right) / 2
        )
        y = chart_bottom - sale['ticket_count'] * chart_plot_height / chart_y_max
        chart_points.append({
            **sale,
            'x': round(x, 2),
            'y': round(y, 2),
            'value_y': round(y - 12, 2),
        })
    chart_line_path = ' '.join(
        '{} {} {}'.format('M' if index == 0 else 'L', point['x'], point['y'])
        for index, point in enumerate(chart_points)
    )

    return {
        'trains': trains,
        'train_count': trains.count(),
        'train_page': Paginator(trains, 10).get_page(request.GET.get('train_page')),
        'schedules': schedules,
        'schedule_count': schedules.count(),
        'schedule_page': Paginator(schedules, 10).get_page(request.GET.get('schedule_page')),
        'drivers': drivers,
        'driver_count': drivers.count(),
        'driver_page': Paginator(driver_list, 10).get_page(request.GET.get('driver_page')),
        'driver_search': driver_search,
        'sales_date': sales_date,
        'sales_date_error': sales_date_error,
        'train_sales': train_sales,
        'daily_sales_total': daily_sales_total,
        'sales_chart': {
            'width': chart_width,
            'height': chart_height,
            'left': chart_left,
            'right': chart_right,
            'bottom': chart_bottom,
            'axis_label_x': chart_left - 12,
            'x_label_y': chart_bottom + 34,
            'ticks': chart_ticks,
            'line_path': chart_line_path,
            'points': chart_points,
        },
    }


@user_passes_test(is_admin, login_url='superuser_login')
def admin_dashboard(request):
    if not request.user.adminprofile.one_time_password:
        return redirect('admin_password_change')
    return render(request, 'Railway_Admin/admin_dashboard.html', _admin_dashboard_context(request))


@user_passes_test(is_admin, login_url='superuser_login')
def booking_list(request):
    if not request.user.adminprofile.one_time_password:
        return redirect('admin_password_change')

    today = timezone.localdate()
    today_start = timezone.make_aware(
        datetime.combine(today, time.min),
        timezone.get_current_timezone(),
    )
    tomorrow_start = today_start + timedelta(days=1)
    today_schedules = (
        TrainSchedule.objects
        .filter(departure_time__gte=today_start, departure_time__lt=tomorrow_start)
        .select_related('train')
        .annotate(
            booked_seat_count=Count(
                'trainticket',
                filter=Q(trainticket__status='booked'),
            )
        )
        .order_by('departure_time', 'train__train_name')
    )

    search_query = request.GET.get('q', '').strip()
    bookings = (
        TrainTicket.objects
        .filter(status='booked')
        .select_related('user', 'train_schedule__train')
        .order_by('-booking_time', '-pk')
    )
    if search_query:
        bookings = bookings.filter(
            Q(user__username__icontains=search_query)
            | Q(user__email__icontains=search_query)
            | Q(passenger_name__icontains=search_query)
            | Q(passenger_phone_number__icontains=search_query)
            | Q(train_schedule__train__train_name__icontains=search_query)
            | Q(train_schedule__train__train_number__icontains=search_query)
            | Q(train_schedule__source_station__icontains=search_query)
            | Q(train_schedule__destination_station__icontains=search_query)
            | Q(confirmation_number__icontains=search_query)
        )

    today_schedule_page = Paginator(today_schedules, 10).get_page(
        request.GET.get('today_page')
    )
    booking_page = Paginator(bookings, 10).get_page(request.GET.get('page'))
    return render(request, 'Railway_Admin/booking_list.html', {
        'booking_page': booking_page,
        'today_schedule_page': today_schedule_page,
        'search_query': search_query,
        'today': today,
        'today_schedules': today_schedules,
        'train_count': TrainInformation.objects.count(),
        'schedule_count': TrainSchedule.objects.count(),
        'driver_count': TrainDriverInformation.objects.count(),
    })


@user_passes_test(is_admin, login_url='superuser_login')
@require_GET
def train_export(request):
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = 'Trains'
    worksheet.append(['Train Number', 'Train Name', 'Total Seats'])

    for train in TrainInformation.objects.order_by('train_number'):
        worksheet.append([train.train_number, train.train_name, train.total_seats])

    output = BytesIO()
    workbook.save(output)
    response = HttpResponse(
        output.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response['Content-Disposition'] = 'attachment; filename="trains.xlsx"'
    return response


@user_passes_test(is_admin, login_url='superuser_login')
@require_POST
def train_import(request):
    uploaded_file = request.FILES.get('file')
    if not uploaded_file or not uploaded_file.name.lower().endswith('.xlsx'):
        return JsonResponse({'success': False, 'error': 'Choose an .xlsx Excel file.'}, status=400)

    try:
        workbook = load_workbook(uploaded_file, read_only=True, data_only=True)
        worksheet = workbook.active
        rows = worksheet.iter_rows(values_only=True)
        headers = next(rows, None)
        if not headers:
            return JsonResponse({'success': False, 'error': 'The Excel sheet is empty.'}, status=400)

        header_indexes = {
            str(value).strip().lower(): index
            for index, value in enumerate(headers)
            if value is not None
        }
        required_headers = ('train number', 'train name', 'total seats')
        if any(header not in header_indexes for header in required_headers):
            return JsonResponse({
                'success': False,
                'error': 'Required headers: Train Number, Train Name, Total Seats.',
            }, status=400)

        valid_trains = []
        errors = []
        seen_train_numbers = set()
        for row_number, row in enumerate(rows, start=2):
            if not any(value is not None and str(value).strip() for value in row):
                continue

            def value_for(header):
                index = header_indexes[header]
                return row[index] if index < len(row) else None

            raw_number = value_for('train number')
            if isinstance(raw_number, float) and raw_number.is_integer():
                train_number = str(int(raw_number))
            else:
                train_number = str(raw_number or '').strip()
            train_name = str(value_for('train name') or '').strip()
            try:
                seats_value = float(value_for('total seats'))
                total_seats = int(seats_value)
                if not seats_value.is_integer() or total_seats <= 0:
                    raise ValueError
            except (TypeError, ValueError, OverflowError):
                total_seats = 0

            if not train_number or not train_name or total_seats <= 0:
                errors.append(f'Row {row_number}: train number, train name, and positive whole-number seats are required.')
            elif train_number in seen_train_numbers:
                errors.append(f'Row {row_number}: duplicate train number {train_number}.')
            else:
                seen_train_numbers.add(train_number)
                valid_trains.append({
                    'train_number': train_number,
                    'train_name': train_name,
                    'total_seats': total_seats,
                })
        workbook.close()
    except (InvalidFileException, BadZipFile, OSError, ValueError, IndexError):
        return JsonResponse({'success': False, 'error': 'Could not read this Excel file.'}, status=400)

    if errors:
        return JsonResponse({'success': False, 'error': ' '.join(errors[:10])}, status=400)
    if not valid_trains:
        return JsonResponse({'success': False, 'error': 'The Excel sheet contains no train rows.'}, status=400)

    created_count = 0
    updated_count = 0
    with transaction.atomic():
        for train_data in valid_trains:
            _, created = TrainInformation.objects.update_or_create(
                train_number=train_data['train_number'],
                defaults={
                    'train_name': train_data['train_name'],
                    'total_seats': train_data['total_seats'],
                },
            )
            if created:
                created_count += 1
            else:
                updated_count += 1

    return JsonResponse({
        'success': True,
        'created': created_count,
        'updated': updated_count,
    })


@user_passes_test(is_admin, login_url='superuser_login')
@require_GET
def schedule_export(request):
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = 'Schedules'
    worksheet.append([
        'Schedule ID', 'Train Number', 'Source Station', 'Destination Station',
        'Departure Time', 'Arrival Time', 'AC Ticket Price',
        'Snigdha Ticket Price', 'S. Chair Ticket Price',
    ])
    worksheet.freeze_panes = 'A2'
    for schedule in TrainSchedule.objects.select_related('train').order_by('departure_time', 'pk'):
        worksheet.append([
            schedule.pk,
            schedule.train.train_number,
            schedule.source_station,
            schedule.destination_station,
            timezone.localtime(schedule.departure_time).replace(tzinfo=None),
            timezone.localtime(schedule.arrival_time).replace(tzinfo=None),
            schedule.ac_ticket_price,
            schedule.singdha_ticket_price,
            schedule.s_chair_ticket_price,
        ])

    output = BytesIO()
    workbook.save(output)
    response = HttpResponse(
        output.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response['Content-Disposition'] = 'attachment; filename="train-schedules.xlsx"'
    return response


@user_passes_test(is_admin, login_url='superuser_login')
@require_POST
def schedule_import(request):
    uploaded_file = request.FILES.get('file')
    if not uploaded_file or not uploaded_file.name.lower().endswith('.xlsx'):
        return JsonResponse({'success': False, 'error': 'Choose an .xlsx Excel file.'}, status=400)

    try:
        workbook = load_workbook(uploaded_file, read_only=True, data_only=True)
        worksheet = workbook.active
        rows = worksheet.iter_rows(values_only=True)
        headers = next(rows, None)
        if not headers:
            workbook.close()
            return JsonResponse({'success': False, 'error': 'The Excel sheet is empty.'}, status=400)

        header_indexes = {
            str(value).strip().lower(): index
            for index, value in enumerate(headers)
            if value is not None
        }
        has_travel_date = 'travel date' in header_indexes
        required_headers = (
            'train number', 'source station', 'destination station',
            'departure time', 'arrival time',
        )
        if any(header not in header_indexes for header in required_headers):
            workbook.close()
            return JsonResponse({
                'success': False,
                'error': 'Required headers: Train Number, Source Station, Destination Station, Departure Time, Arrival Time.',
            }, status=400)

        trains_by_number = {
            train.train_number: train
            for train in TrainInformation.objects.all()
        }
        valid_schedules = []
        errors = []
        seen_schedule_identifiers = set()

        def cell_value(row, header):
            index = header_indexes.get(header)
            return row[index] if index is not None and index < len(row) else None

        def parse_schedule_price(value):
            if value is None or str(value).strip() == '':
                return None
            if isinstance(value, bool):
                raise ValueError
            try:
                numeric = Decimal(str(value).strip())
            except InvalidOperation as exc:
                raise ValueError from exc
            if (
                not numeric.is_finite()
                or numeric < 0
                or numeric != numeric.to_integral_value()
            ):
                raise ValueError
            return int(numeric)

        for row_number, row in enumerate(rows, start=2):
            if not any(value is not None and str(value).strip() for value in row):
                continue

            raw_train_number = cell_value(row, 'train number')
            if isinstance(raw_train_number, float) and raw_train_number.is_integer():
                train_number = str(int(raw_train_number))
            else:
                train_number = str(raw_train_number or '').strip()
            train = trains_by_number.get(train_number)
            source_station = str(cell_value(row, 'source station') or '').strip()
            destination_station = str(cell_value(row, 'destination station') or '').strip()
            try:
                departure_value = _parse_excel_datetime_or_time(
                    cell_value(row, 'departure time'),
                    workbook.epoch,
                )
                arrival_value = _parse_excel_datetime_or_time(
                    cell_value(row, 'arrival time'),
                    workbook.epoch,
                )
                if has_travel_date:
                    travel_date = _parse_excel_travel_date(
                        cell_value(row, 'travel date'),
                        workbook.epoch,
                    )
                    departure_clock = (
                        departure_value.time()
                        if isinstance(departure_value, datetime)
                        else departure_value
                    ).replace(tzinfo=None)
                    arrival_clock = (
                        arrival_value.time()
                        if isinstance(arrival_value, datetime)
                        else arrival_value
                    ).replace(tzinfo=None)
                    departure_time = datetime.combine(travel_date, departure_clock)
                    arrival_date = travel_date + (
                        timedelta(days=1)
                        if arrival_clock <= departure_clock
                        else timedelta()
                    )
                    arrival_time = datetime.combine(arrival_date, arrival_clock)
                else:
                    if not isinstance(departure_value, datetime) or not isinstance(arrival_value, datetime):
                        raise ValueError
                    departure_time = departure_value
                    arrival_time = arrival_value
                    if settings.USE_TZ:
                        departure_time = _make_schedule_datetime_aware(departure_time)
                        arrival_time = _make_schedule_datetime_aware(arrival_time)
                    if arrival_time <= departure_time:
                        arrival_clock = (
                            arrival_time.timetz()
                            if timezone.is_aware(arrival_time)
                            else arrival_time.time()
                        )
                        arrival_time = datetime.combine(
                            departure_time.date() + timedelta(days=1),
                            arrival_clock,
                        )
                departure_time = _make_schedule_datetime_aware(departure_time)
                arrival_time = _make_schedule_datetime_aware(arrival_time)
                if arrival_time <= departure_time:
                    raise ValueError
                prices = {
                    'ac_ticket_price': parse_schedule_price(cell_value(row, 'ac ticket price')),
                    'singdha_ticket_price': parse_schedule_price(cell_value(row, 'snigdha ticket price')),
                    's_chair_ticket_price': parse_schedule_price(cell_value(row, 's. chair ticket price')),
                }
            except (TypeError, ValueError, OverflowError):
                errors.append(f'Row {row_number}: enter valid departure/arrival times and non-negative whole-number fares.')
                continue

            raw_schedule_id = cell_value(row, 'schedule id')
            try:
                if raw_schedule_id is None or (
                    isinstance(raw_schedule_id, str) and not raw_schedule_id.strip()
                ):
                    schedule_id = None
                    schedule_identifier_key = None
                else:
                    raw_id_text = str(raw_schedule_id).strip()
                    try:
                        numeric_id = Decimal(raw_id_text)
                    except InvalidOperation:
                        if (
                            not isinstance(raw_schedule_id, str)
                            or not raw_id_text[0].isalpha()
                            or not all(character.isalnum() or character in "_-" for character in raw_id_text)
                        ):
                            raise ValueError
                        # The model has no external-ID field, so labels only identify rows in this upload.
                        schedule_id = None
                        schedule_identifier_key = ("external", raw_id_text.casefold())
                    else:
                        if (
                            isinstance(raw_schedule_id, bool)
                            or not numeric_id.is_finite()
                            or numeric_id <= 0
                            or numeric_id != numeric_id.to_integral_value()
                        ):
                            raise ValueError
                        schedule_id = int(numeric_id)
                        schedule_identifier_key = ("database", schedule_id)
            except (InvalidOperation, TypeError, ValueError, OverflowError):
                errors.append(
                    f'Row {row_number}: Schedule ID must be blank, a positive whole number, '
                    'or an alphanumeric identifier.'
                )
                continue

            if not train:
                errors.append(f'Row {row_number}: train number {train_number or "(blank)"} was not found.')
            elif not source_station or not destination_station:
                errors.append(f'Row {row_number}: source and destination stations are required.')
            elif (
                schedule_identifier_key is not None
                and schedule_identifier_key in seen_schedule_identifiers
            ):
                errors.append(f'Row {row_number}: duplicate Schedule ID {raw_schedule_id}.')
            else:
                if schedule_identifier_key is not None:
                    seen_schedule_identifiers.add(schedule_identifier_key)
                valid_schedules.append({
                    'id': schedule_id,
                    'train': train,
                    'source_station': source_station,
                    'destination_station': destination_station,
                    'departure_time': departure_time,
                    'arrival_time': arrival_time,
                    **prices,
                })
        workbook.close()
    except (InvalidFileException, BadZipFile, OSError, ValueError, IndexError):
        return JsonResponse({'success': False, 'error': 'Could not read this Excel file.'}, status=400)

    existing_schedule_ids = set(TrainSchedule.objects.filter(
        pk__in=[row['id'] for row in valid_schedules if row['id'] is not None]
    ).values_list('pk', flat=True))
    for row in valid_schedules:
        if row['id'] is not None and row['id'] not in existing_schedule_ids:
            errors.append(f'Schedule ID {row["id"]} was not found.')

    if errors:
        return JsonResponse({'success': False, 'error': ' '.join(errors[:10])}, status=400)
    if not valid_schedules:
        return JsonResponse({'success': False, 'error': 'The Excel sheet contains no schedule rows.'}, status=400)

    created_count = 0
    updated_count = 0
    with transaction.atomic():
        for row in valid_schedules:
            schedule_id = row.pop('id')
            if schedule_id is None:
                TrainSchedule.objects.create(**row)
                created_count += 1
            else:
                TrainSchedule.objects.filter(pk=schedule_id).update(**row)
                updated_count += 1

    return JsonResponse({
        'success': True,
        'created': created_count,
        'updated': updated_count,
    })


@user_passes_test(is_admin, login_url='superuser_login')
def train_create(request):
    if request.method == 'POST':
        train_number = request.POST.get('train_number')
        train_name = request.POST.get('train_name')
        total_seats = request.POST.get('total_seats')

        if TrainInformation.objects.filter(train_number=train_number).exists():
            return JsonResponse({'success': False, 'error': 'Train number already exists.'})

        train = TrainInformation.objects.create(
            train_number=train_number, train_name=train_name, total_seats=total_seats
        )
        return JsonResponse({
            'success': True,
            'id': train.pk,
            'train_number': train.train_number,
            'train_name': train.train_name,
            'total_seats': train.total_seats,
        })

    return JsonResponse({'success': False, 'error': 'Invalid request.'})


@user_passes_test(is_admin, login_url='superuser_login')
def train_get(request, pk):
    train = get_object_or_404(TrainInformation, pk=pk)
    return JsonResponse({
        'id': train.pk,
        'train_number': train.train_number,
        'train_name': train.train_name,
        'total_seats': train.total_seats,
    })


@user_passes_test(is_admin, login_url='superuser_login')
def train_edit(request, pk):
    train = get_object_or_404(TrainInformation, pk=pk)
    if request.method == 'POST':
        train_number = request.POST.get('train_number')
        if TrainInformation.objects.filter(train_number=train_number).exclude(pk=pk).exists():
            return JsonResponse({'success': False, 'error': 'Train number already exists.'})
        train.train_number = train_number
        train.train_name = request.POST.get('train_name')
        train.total_seats = request.POST.get('total_seats')
        train.save()
        return JsonResponse({'success': True})
    return JsonResponse({'success': False, 'error': 'Invalid request.'})


@user_passes_test(is_admin, login_url='superuser_login')
def train_delete(request, pk):
    if request.method == 'POST':
        get_object_or_404(TrainInformation, pk=pk).delete()
        return JsonResponse({'success': True})
    return JsonResponse({'success': False, 'error': 'Invalid request.'})


@user_passes_test(is_admin, login_url='superuser_login')
def schedule_create(request):
    if request.method == 'POST':
        departure_time = parse_datetime(request.POST.get('departure_time', ''))
        arrival_time = parse_datetime(request.POST.get('arrival_time', ''))

        if not departure_time or not arrival_time:
            return JsonResponse({
                'success': False,
                'error': 'Valid departure and arrival times are required.',
            })

        if timezone.is_naive(departure_time):
            departure_time = timezone.make_aware(departure_time)
        if timezone.is_naive(arrival_time):
            arrival_time = timezone.make_aware(arrival_time)

        def parse_price(field):
            val = request.POST.get(field, '').strip()
            return int(val) if val else None

        TrainSchedule.objects.create(
            train_id=request.POST.get('train'),
            departure_time=departure_time,
            arrival_time=arrival_time,
            source_station=request.POST.get('source_station'),
            destination_station=request.POST.get('destination_station'),
            ac_ticket_price=parse_price('ac_ticket_price'),
            singdha_ticket_price=parse_price('singdha_ticket_price'),
            s_chair_ticket_price=parse_price('s_chair_ticket_price'),
        )
        return JsonResponse({'success': True})

    return JsonResponse({'success': False, 'error': 'Invalid request.'})


@user_passes_test(is_admin, login_url='superuser_login')
def schedule_get(request, pk):
    schedule = get_object_or_404(TrainSchedule, pk=pk)
    return JsonResponse({
        'id': schedule.pk,
        'train': schedule.train_id,
        'source_station': schedule.source_station,
        'destination_station': schedule.destination_station,
        'departure_time': timezone.localtime(schedule.departure_time).strftime('%Y-%m-%dT%H:%M'),
        'arrival_time': timezone.localtime(schedule.arrival_time).strftime('%Y-%m-%dT%H:%M'),
    })


@user_passes_test(is_admin, login_url='superuser_login')
def schedule_edit(request, pk):
    schedule = get_object_or_404(TrainSchedule, pk=pk)
    if request.method == 'POST':
        departure_time = parse_datetime(request.POST.get('departure_time', ''))
        arrival_time = parse_datetime(request.POST.get('arrival_time', ''))
        if not departure_time or not arrival_time:
            return JsonResponse({'success': False, 'error': 'Valid departure and arrival times are required.'})
        schedule.train_id = request.POST.get('train')
        schedule.source_station = request.POST.get('source_station')
        schedule.destination_station = request.POST.get('destination_station')
        schedule.departure_time = timezone.make_aware(departure_time) if timezone.is_naive(departure_time) else departure_time
        schedule.arrival_time = timezone.make_aware(arrival_time) if timezone.is_naive(arrival_time) else arrival_time
        schedule.save()
        return JsonResponse({'success': True})
    return JsonResponse({'success': False, 'error': 'Invalid request.'})


@user_passes_test(is_admin, login_url='superuser_login')
def schedule_delete(request, pk):
    if request.method == 'POST':
        get_object_or_404(TrainSchedule, pk=pk).delete()
        return JsonResponse({'success': True})
    return JsonResponse({'success': False, 'error': 'Invalid request.'})


@user_passes_test(is_admin, login_url='superuser_login')
def driver_create(request):
    if request.method == 'POST':
        license_number = request.POST.get('license_number')

        if TrainDriverInformation.objects.filter(license_number=license_number).exists():
            return JsonResponse({'success': False, 'error': 'License number already exists.'})

        TrainDriverInformation.objects.create(
            train_id=request.POST.get('train'),
            driver_name=request.POST.get('driver_name'),
            license_number=license_number,
            contact_number=request.POST.get('contact_number'),
        )
        return JsonResponse({'success': True})

    return JsonResponse({'success': False, 'error': 'Invalid request.'})


@user_passes_test(is_admin, login_url='superuser_login')
def driver_get(request, pk):
    driver = get_object_or_404(TrainDriverInformation, pk=pk)
    return JsonResponse({
        'id': driver.pk,
        'train': driver.train_id,
        'driver_name': driver.driver_name,
        'license_number': driver.license_number,
        'contact_number': driver.contact_number,
    })


@user_passes_test(is_admin, login_url='superuser_login')
def driver_edit(request, pk):
    driver = get_object_or_404(TrainDriverInformation, pk=pk)
    if request.method == 'POST':
        license_number = request.POST.get('license_number')
        if TrainDriverInformation.objects.filter(license_number=license_number).exclude(pk=pk).exists():
            return JsonResponse({'success': False, 'error': 'License number already exists.'})
        driver.train_id = request.POST.get('train')
        driver.driver_name = request.POST.get('driver_name')
        driver.license_number = license_number
        driver.contact_number = request.POST.get('contact_number')
        driver.save()
        return JsonResponse({'success': True})
    return JsonResponse({'success': False, 'error': 'Invalid request.'})


@user_passes_test(is_admin, login_url='superuser_login')
def driver_delete(request, pk):
    if request.method == 'POST':
        get_object_or_404(TrainDriverInformation, pk=pk).delete()
        return JsonResponse({'success': True})
    return JsonResponse({'success': False, 'error': 'Invalid request.'})

@user_passes_test(is_admin, login_url='superuser_login')
def admin_profile(request):
    profile = request.user.adminprofile
    return render(request, 'Railway_Admin/admin_profile.html', {'profile': profile})


@user_passes_test(is_admin, login_url='superuser_login')
def admin_profile_update(request):
    profile = request.user.adminprofile

    if request.method == 'POST':
        full_name = request.POST.get('full_name')
        email = request.POST.get('email')
        designation = request.POST.get('designation')
        phone_number = request.POST.get('phone_number')

        current_password = request.POST.get('current_password')
        new_password = request.POST.get('new_password')
        confirm_password = request.POST.get('confirm_password')

        # Email/phone uniqueness check (exclude nijer profile)
        if AdminProfile.objects.filter(email=email).exclude(pk=profile.pk).exists():
            return JsonResponse({'success': False, 'error': 'Email already in use.'})
        if AdminProfile.objects.filter(phone_number=phone_number).exclude(pk=profile.pk).exists():
            return JsonResponse({'success': False, 'error': 'Phone number already in use.'})
        if Profile.objects.filter(phone_number=phone_number).exists():
            return JsonResponse({
                'success': False,
                'error': 'Phone number already belongs to a passenger account.',
            })

        # Password change (optional)
        if new_password or current_password or confirm_password:
            if not request.user.check_password(current_password):
                return JsonResponse({'success': False, 'error': 'Current password is incorrect.'})
            if new_password != confirm_password:
                return JsonResponse({'success': False, 'error': 'New passwords do not match.'})
            if len(new_password) < 8:
                return JsonResponse({'success': False, 'error': 'Password must be at least 8 characters.'})

            request.user.set_password(new_password)
            request.user.save()

        profile.full_name = full_name
        profile.email = email
        profile.designation = designation
        profile.phone_number = phone_number
        profile.save()

        # Password change hoile session invalidate hoye jay, tai re-login lagbe
        if new_password:
            return JsonResponse({'success': True, 'password_changed': True, 'redirect_url': reverse('superuser_login')})

        return JsonResponse({'success': True, 'password_changed': False})

    return JsonResponse({'success': False, 'error': 'Invalid request.'})


def superuser_logout(request):
    logout(request)
    return redirect('home_page')


