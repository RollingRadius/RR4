/// Cancel booking / Book another truck / Cancel trip / Booking settings / Edit vehicle provider for a trip in RR web
/// (LP + RR-ops only). Each action runs at once against RR (no separate sync): POST /api/rr/cancel-booking | rebook |
/// cancel-trip | edit-vehicle-provider, PATCH /api/rr/booking-settings.
/// Rules and decisions: md/RR_BOOKING_CANCEL_RULES.md, md/RR_VEHICLE_OWNERSHIP_AND_HIRE.md section 13a.
library;

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'package:fleet_management/data/models/trip_model.dart';
import 'package:fleet_management/l10n/app_localizations.dart';
import 'package:fleet_management/presentation/widgets/rr_login_dialog.dart';
import 'package:fleet_management/providers/auth_provider.dart';
import 'package:fleet_management/providers/rr_sync_provider.dart';

const _danger = Color(0xFFC62828);
const _dangerBg = Color(0xFFFFEBEE);

/// A loaded weight or weight slip on our trip: the booking can never be cancelled (same as RR web).
bool tripHasLoadedWeight(TripModel t) =>
    (t.s3LoadedTruckWeightKg ?? '').isNotEmpty || (t.s3LoadedWeightSlipUrl ?? '').isNotEmpty;

bool canCancelBooking(TripModel t) =>
    t.rrTripId != null && t.status != 'cancelled' && !t.isBookingCancelled && !tripHasLoadedWeight(t);
bool canRebook(TripModel t) => t.rrTripId != null && t.status != 'cancelled' && t.isBookingCancelled;
bool canCancelTrip(TripModel t) => t.rrTripId != null && t.status != 'cancelled' && t.isBookingCancelled;
/// RR web's Booking settings / Edit vehicle provider: only after a booking, not on a cancelled trip (user 2026-12-01).
bool canEditBooking(TripModel t) => t.rrTripId != null && t.status != 'cancelled' && !t.isBookingCancelled;

/// RR web's booking amount (manage-bidding, test + prod): 999 - 99,999,999, up to 5 decimals (user 2026-12-01).
final bookingAmountFormatter = FilteringTextInputFormatter.allow(RegExp(r'^\d{0,8}(\.\d{0,5})?'));
bool validBookingAmount(String text) {
  final t = text.trim();
  final v = double.tryParse(t);
  return v != null && RegExp(r'^\d+(\.\d{1,5})?$').hasMatch(t) && v >= 999 && v <= 99999999;
}

/// The trip's own date: RR's trip-level back date when one was picked, else its creation time (local).
DateTime? tripDate(TripModel t) => DateTime.tryParse(t.rrBackEntryDate ?? t.createdAt ?? '')?.toLocal();

/// Date, then time - RR web's datetime-local field. [first]..[last] limit the date; null when cancelled.
Future<DateTime?> pickDateTime(BuildContext context, {DateTime? initial, DateTime? first, DateTime? last}) async {
  final now = DateTime.now();
  final lastDate = last ?? DateTime(2100);
  var init = initial ?? (now.isAfter(lastDate) ? lastDate : now);
  final firstDate = first ?? DateTime(2000);
  if (init.isBefore(firstDate)) init = firstDate;
  if (init.isAfter(lastDate)) init = lastDate;
  final d = await showDatePicker(context: context, initialDate: init, firstDate: firstDate, lastDate: lastDate);
  if (d == null || !context.mounted) return null;
  final t = await showTimePicker(context: context, initialTime: TimeOfDay.fromDateTime(init));
  if (t == null) return null;
  return DateTime(d.year, d.month, d.day, t.hour, t.minute);
}

String fmtDateTime(DateTime d) =>
    '${d.day.toString().padLeft(2, '0')}/${d.month.toString().padLeft(2, '0')}/${d.year} '
    '${d.hour.toString().padLeft(2, '0')}:${d.minute.toString().padLeft(2, '0')}';

/// FastAPI's `detail` is a String for our refusals and a List for 422 validation errors.
String _errorText(Object e, AppLocalizations l10n) {
  if (e is DioException) {
    final detail = (e.response?.data is Map) ? (e.response!.data as Map)['detail'] : null;
    if (detail is String && detail.isNotEmpty) return detail;
    if (detail is List && detail.isNotEmpty) {
      final first = detail.first;
      if (first is Map && first['msg'] is String) return first['msg'] as String;
    }
  }
  return l10n.bookingActionFailed;
}

void _snack(BuildContext context, String text, {bool ok = true}) {
  ScaffoldMessenger.of(context).showSnackBar(SnackBar(
    content: Text(text),
    backgroundColor: ok ? const Color(0xFF2E7D32) : _danger,
    behavior: SnackBarBehavior.floating,
    duration: Duration(seconds: ok ? 3 : 6),
  ));
}

/// Step 1: red warning + required description. Returns the description, or null when cancelled.
Future<String?> _reasonDialog(BuildContext context, {required String title, required List<String> points,
    required int maxLength, required String actionLabel}) {
  final l10n = AppLocalizations.of(context);
  final ctrl = TextEditingController();
  return showDialog<String>(
    context: context,
    barrierDismissible: false,
    builder: (ctx) => StatefulBuilder(builder: (ctx, setState) {
      final valid = ctrl.text.trim().isNotEmpty;
      return AlertDialog(
        title: Row(children: [
          const Icon(Icons.warning_amber_rounded, color: _danger),
          const SizedBox(width: 8),
          Expanded(child: Text(title, style: const TextStyle(color: _danger, fontWeight: FontWeight.w700))),
        ]),
        content: SingleChildScrollView(
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
            Container(
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(color: _dangerBg, borderRadius: BorderRadius.circular(8)),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                for (final p in points)
                  Padding(
                    padding: const EdgeInsets.only(bottom: 4),
                    child: Text('• $p', style: const TextStyle(fontSize: 13)),
                  ),
              ]),
            ),
            const SizedBox(height: 12),
            Text(l10n.bookingReasonLabel, style: const TextStyle(fontWeight: FontWeight.w600)),
            const SizedBox(height: 6),
            TextField(
              controller: ctrl,
              maxLength: maxLength,
              maxLines: 4,
              minLines: 3,
              inputFormatters: [LengthLimitingTextInputFormatter(maxLength)],
              onChanged: (_) => setState(() {}),
              decoration: InputDecoration(
                hintText: l10n.bookingReasonHint,
                border: const OutlineInputBorder(),
              ),
            ),
          ]),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: Text(l10n.commonCancel)),
          FilledButton(
            style: FilledButton.styleFrom(backgroundColor: _danger),
            onPressed: valid ? () => Navigator.pop(ctx, ctrl.text.trim()) : null,
            child: Text(actionLabel),
          ),
        ],
      );
    }),
  );
}

/// Step 2: "Are you sure?" - cannot be undone.
Future<bool> _sureDialog(BuildContext context, String message, String yesLabel) async {
  final l10n = AppLocalizations.of(context);
  final ok = await showDialog<bool>(
    context: context,
    barrierDismissible: false,
    builder: (ctx) => AlertDialog(
      title: Text(l10n.bookingAreYouSure),
      content: Text(message),
      actions: [
        TextButton(onPressed: () => Navigator.pop(ctx, false), child: Text(l10n.bookingNoGoBack)),
        FilledButton(
          style: FilledButton.styleFrom(backgroundColor: _danger),
          onPressed: () => Navigator.pop(ctx, true),
          child: Text(yesLabel),
        ),
      ],
    ),
  );
  return ok == true;
}

/// Cancel booking. Returns true when it was cancelled.
Future<bool> runCancelBooking(BuildContext context, WidgetRef ref, TripModel trip) async {
  final l10n = AppLocalizations.of(context);
  if (tripHasLoadedWeight(trip)) {
    _snack(context, l10n.bookingWeightRecorded, ok: false);
    return false;
  }
  final reason = await _reasonDialog(context,
      title: l10n.bookingCancelTitle,
      maxLength: 500,
      actionLabel: l10n.commonContinue,
      points: [l10n.bookingCancelPointRr, l10n.bookingCancelPointTrip, l10n.bookingCancelPointNext,
               l10n.bookingCancelPointNoUndo]);
  if (reason == null || !context.mounted) return false;
  if (!await _sureDialog(context, l10n.bookingCancelSure(trip.vehicleNumber ?? '—'), l10n.bookingCancelYes)) {
    return false;
  }
  if (!context.mounted) return false;
  try {
    await runRrAction(context, ref, () => ref.read(dioProvider).post(
        '/api/rr/cancel-booking/${trip.id}', data: {'reason': reason},
        options: Options(receiveTimeout: const Duration(seconds: 90))));
    if (context.mounted) _snack(context, l10n.bookingCancelDone);
    return true;
  } catch (e) {
    if (context.mounted) _snack(context, _errorText(e, l10n), ok: false);
    return false;
  }
}

/// Cancel trip (only when no truck is booked). Returns true when it was cancelled.
Future<bool> runCancelTrip(BuildContext context, WidgetRef ref, TripModel trip) async {
  final l10n = AppLocalizations.of(context);
  if (!trip.isBookingCancelled) {
    _snack(context, l10n.bookingCancelTripBookedFirst, ok: false);
    return false;
  }
  final reason = await _reasonDialog(context,
      title: l10n.bookingCancelTripTitle,
      maxLength: 1000,
      actionLabel: l10n.commonContinue,
      points: [l10n.bookingCancelTripPointRr, l10n.bookingCancelTripPointReason, l10n.bookingCancelTripPointNoUndo]);
  if (reason == null || !context.mounted) return false;
  if (!await _sureDialog(context, l10n.bookingCancelTripSure(trip.rrTripNumber ?? trip.tripNumber),
      l10n.bookingCancelTripYes)) {
    return false;
  }
  if (!context.mounted) return false;
  try {
    await runRrAction(context, ref, () => ref.read(dioProvider).post(
        '/api/rr/cancel-trip/${trip.id}', data: {'reason': reason},
        options: Options(receiveTimeout: const Duration(seconds: 90))));
    if (context.mounted) _snack(context, l10n.bookingCancelTripDone);
    return true;
  } catch (e) {
    if (context.mounted) _snack(context, _errorText(e, l10n), ok: false);
    return false;
  }
}

/// Book another truck after a cancelled booking. Returns true when it was booked.
Future<bool> runRebook(BuildContext context, WidgetRef ref, TripModel trip) async {
  final booked = await Navigator.of(context).push<bool>(MaterialPageRoute(
    fullscreenDialog: true,
    builder: (_) => RebookTruckScreen(trip: trip),
  ));
  return booked == true;
}

class RebookTruckScreen extends ConsumerStatefulWidget {
  final TripModel trip;
  const RebookTruckScreen({super.key, required this.trip});

  @override
  ConsumerState<RebookTruckScreen> createState() => _RebookTruckScreenState();
}

class _RebookTruckScreenState extends ConsumerState<RebookTruckScreen> {
  final _phoneCtrl = TextEditingController();
  final _amountCtrl = TextEditingController();
  final _driverCtrl = TextEditingController();
  bool _busy = false;
  String? _error;
  // RR web's Confirm Booking "Booking Date And Time": empty = now; else not before the trip's date, not in the future
  DateTime? _bookingDate;
  Map<String, dynamic>? _provider;                  // {user_id, name, ...}
  List<Map<String, dynamic>> _companies = [];
  String? _companyId;                               // [_ownTrucks] = no company: booked to the person himself
  // RR web books a truck to a company or to a person with no company (participant_user_id), user 2026-11-24
  static const _ownTrucks = '__own_trucks__';
  List<Map<String, dynamic>> _vehicles = [];
  Map<String, dynamic>? _vehicle;                   // {rr_vehicle_id, number, driver_id, driver_name}
  String? _driverId;
  String? _driverName;
  List<Map<String, dynamic>> _driverResults = [];
  // Truck owners whose booking on this trip was cancelled: RR refuses all their trucks (user, 2026-11-27).
  Set<String> _cancelledCompanies = {};        // truck owners RR won't book again (their trucks greyed out)
  Set<String> _cancelledUsers = {};
  Set<String> _participantCompanies = {};      // anyone who already has an offer on the trip can't be booked to
  Set<String> _participantUsers = {};

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _loadCancelledOwners());
  }

  Future<void> _loadCancelledOwners() async {
    try {
      final r = await ref.read(dioProvider).get('/api/rr/cancelled-providers/${widget.trip.id}');
      final data = Map<String, dynamic>.from(r.data as Map);
      if (!mounted) return;
      setState(() {
        _cancelledCompanies = ((data['companies'] as List?) ?? []).cast<String>().toSet();
        _cancelledUsers = ((data['users'] as List?) ?? []).cast<String>().toSet();
        final participants = Map<String, dynamic>.from((data['participants'] as Map?) ?? const {});
        _participantCompanies = ((participants['companies'] as List?) ?? []).cast<String>().toSet();
        _participantUsers = ((participants['users'] as List?) ?? []).cast<String>().toSet();
      });
    } catch (_) {
      // Best effort: the server refuses a cancelled owner on Book anyway.
    }
  }

  /// RR's two checks (user 2026-11-28; the server refuses the same): a company / person who already has an offer on
  /// this trip can't be booked to again (RR's insert check), and a truck whose REAL owner has an offer RR won't reuse
  /// can't be booked (RR looks the offer up by the truck's owner - also for a hired truck).
  bool get _providerCancelled => _provider != null && _participantUsers.contains(_provider!['user_id']);

  bool _participantCancelled(String id) =>
      id == _ownTrucks ? _providerCancelled : _participantCompanies.contains(id);

  bool _truckCancelled(Map<String, dynamic> v) {
    final company = v['owner_company_id'] as String?;
    if (company != null && company.isNotEmpty) return _cancelledCompanies.contains(company);
    final person = v['owner_user_id'] as String?;
    return person != null && _cancelledUsers.contains(person);
  }

  @override
  void dispose() {
    _phoneCtrl.dispose();
    _amountCtrl.dispose();
    _driverCtrl.dispose();
    super.dispose();
  }

  Future<T?> _call<T>(Future<T> Function() f) async {
    setState(() { _busy = true; _error = null; });
    try {
      return await runRrAction(context, ref, f);
    } catch (e) {
      if (mounted) setState(() => _error = _errorText(e, AppLocalizations.of(context)));
      return null;
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _findProvider() async {
    final phone = _phoneCtrl.text.trim();
    if (phone.isEmpty) return;
    final dio = ref.read(dioProvider);
    final r = await _call(() => dio.get('/api/rr/vehicle-provider-user', queryParameters: {'phone': phone}));
    if (r == null || !mounted) return;
    final user = Map<String, dynamic>.from(r.data as Map);
    final c = await _call(() => dio.get('/api/rr/partner-companies', queryParameters: {'user_id': user['user_id']}));
    if (!mounted) return;
    setState(() {
      _provider = user;
      _companies = ((c?.data as Map?)?['companies'] as List? ?? []).cast<Map<String, dynamic>>();
      _companyId = null; _vehicles = []; _vehicle = null; _driverId = null; _driverName = null;
    });
    if (_companies.isEmpty && !_providerCancelled) await _pickCompany(_ownTrucks);   // no company: his own trucks at once
  }

  Future<void> _pickCompany(String id) async {
    if (_participantCancelled(id)) return;
    setState(() { _companyId = id; _vehicles = []; _vehicle = null; _driverId = null; _driverName = null; });
    final api = ref.read(rrSyncApiProvider);
    final list = await _call(() => id == _ownTrucks
        ? api.getUserVehicles(_provider!['user_id'] as String)   // his own + hired trucks, no company (as RR web)
        : api.getCompanyVehicles(id));
    if (list != null && mounted) setState(() => _vehicles = list);
  }

  void _pickVehicle(String id) {
    final v = _vehicles.firstWhere((x) => x['rr_vehicle_id'] == id);
    final dId = v['driver_id'] as String? ?? '';
    setState(() {
      _vehicle = v;
      _driverId = dId.isNotEmpty ? dId : null;
      _driverName = dId.isNotEmpty ? v['driver_name'] as String? : null;
    });
  }

  Future<void> _searchDriver() async {
    final q = _driverCtrl.text.trim();
    if (q.isEmpty) return;
    final list = await _call(() => ref.read(rrSyncApiProvider).searchRrUsers(q, driversOnly: true));
    if (list != null && mounted) setState(() => _driverResults = list);
  }

  bool get _ready =>
      _companyId != null && _vehicle != null && _driverId != null && validBookingAmount(_amountCtrl.text);

  Future<void> _book() async {
    final l10n = AppLocalizations.of(context);
    final number = _vehicle!['number'] as String? ?? '';
    if (!await _sureDialog(context, l10n.bookingRebookSure(number, _driverName ?? ''), l10n.bookingRebookYes)) {
      return;
    }
    if (!mounted) return;
    final r = await _call(() => ref.read(dioProvider).post('/api/rr/rebook/${widget.trip.id}', data: {
      'rr_vehicle_id': _vehicle!['rr_vehicle_id'],
      'vehicle_number': number,
      if (_companyId == _ownTrucks) 'transporter_rr_user_id': _provider!['user_id']
      else 'transporter_rr_company_id': _companyId,
      'rr_driver_id': _driverId,
      'booking_amount': double.parse(_amountCtrl.text.trim()),
      if (_bookingDate != null) 'booking_back_date': _bookingDate!.toUtc().toIso8601String(),
    }, options: Options(receiveTimeout: const Duration(seconds: 120))));
    if (r != null && mounted) {
      _snack(context, l10n.bookingRebookDone);
      Navigator.pop(context, true);
    }
  }

  /// A company (or "own trucks") that already has an offer on this trip is greyed out and can't be picked.
  DropdownMenuItem<String> _participantItem(String id, String name, AppLocalizations l10n) {
    final cancelled = _participantCancelled(id);
    return DropdownMenuItem(
      value: id,
      enabled: !cancelled,
      child: Text(cancelled ? '$name — ${l10n.bookingRebookCancelledTag}' : name,
          overflow: TextOverflow.ellipsis,
          style: cancelled ? const TextStyle(color: Color(0xFF9AA4B2)) : null),
    );
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return Scaffold(
      appBar: AppBar(title: Text(l10n.bookingRebookTitle)),
      body: AbsorbPointer(
        absorbing: _busy,
        child: ListView(padding: const EdgeInsets.all(16), children: [
          Container(
            padding: const EdgeInsets.all(10),
            decoration: BoxDecoration(color: const Color(0xFFE3F2FD), borderRadius: BorderRadius.circular(8)),
            child: Text(l10n.bookingRebookIntro(widget.trip.rrTripNumber ?? widget.trip.tripNumber),
                style: const TextStyle(fontSize: 13)),
          ),
          const SizedBox(height: 16),
          Text(l10n.bookingRebookProviderPhone, style: const TextStyle(fontWeight: FontWeight.w600)),
          const SizedBox(height: 6),
          Row(children: [
            Expanded(child: TextField(
              controller: _phoneCtrl,
              keyboardType: TextInputType.phone,
              inputFormatters: [FilteringTextInputFormatter.digitsOnly, LengthLimitingTextInputFormatter(10)],
              decoration: const InputDecoration(border: OutlineInputBorder(), isDense: true),
            )),
            const SizedBox(width: 8),
            FilledButton(onPressed: _findProvider, child: Text(l10n.bookingRebookFind)),
          ]),
          if (_provider != null) ...[
            const SizedBox(height: 8),
            Text('${_provider!['name'] ?? ''}', style: const TextStyle(fontWeight: FontWeight.w600)),
            const SizedBox(height: 12),
            Text(l10n.bookingRebookCompany, style: const TextStyle(fontWeight: FontWeight.w600)),
            const SizedBox(height: 6),
            if (_companies.isEmpty)
              Text(_providerCancelled ? l10n.bookingRebookProviderCancelled : l10n.bookingRebookNoCompanyOwnTrucks,
                  style: TextStyle(color: _providerCancelled ? _danger : const Color(0xFF5F6B7A)))
            else ...[
              DropdownButtonFormField<String>(
                value: _companyId,
                isExpanded: true,
                decoration: const InputDecoration(border: OutlineInputBorder(), isDense: true),
                items: [
                  _participantItem(_ownTrucks, l10n.createTripOwnTrucksOption, l10n),
                  for (final c in _companies) _participantItem(c['rr_company_id'] as String, c['name'] as String? ?? '', l10n)],
                onChanged: (v) { if (v != null) _pickCompany(v); },
              ),
              if (_providerCancelled || _companies.any((c) => _participantCompanies.contains(c['rr_company_id']))) ...[
                const SizedBox(height: 6),
                Text(l10n.bookingRebookProviderCancelled, style: const TextStyle(color: _danger, fontSize: 12)),
              ],
            ],
          ],
          if (_companyId != null) ...[
            const SizedBox(height: 12),
            Text(l10n.bookingRebookTruck, style: const TextStyle(fontWeight: FontWeight.w600)),
            const SizedBox(height: 6),
            if (_vehicles.isEmpty && !_busy)
              Text(_companyId == _ownTrucks ? l10n.bookingRebookNoOwnTrucks : l10n.bookingRebookNoTrucks,
                  style: const TextStyle(color: _danger))
            else ...[
              DropdownButtonFormField<String>(
                value: _vehicle?['rr_vehicle_id'] as String?,
                isExpanded: true,
                decoration: const InputDecoration(border: OutlineInputBorder(), isDense: true),
                items: [for (final v in _vehicles)
                  if (v['rr_vehicle_id'] != widget.trip.rrVehicleId)
                    DropdownMenuItem(
                      value: v['rr_vehicle_id'] as String,
                      enabled: !_truckCancelled(v),
                      child: Text(
                        '${v['number'] ?? ''}${(v['driver_name'] as String? ?? '').isNotEmpty ? '  — ${v['driver_name']}' : ''}'
                        '${_truckCancelled(v) ? '  — ${l10n.bookingRebookCancelledTag}' : ''}',
                        overflow: TextOverflow.ellipsis,
                        style: _truckCancelled(v) ? const TextStyle(color: Color(0xFF9AA4B2)) : null)),
                ],
                onChanged: (v) { if (v != null) _pickVehicle(v); },
              ),
              if (_vehicles.any(_truckCancelled)) ...[
                const SizedBox(height: 6),
                Text(l10n.bookingRebookProviderCancelled, style: const TextStyle(color: _danger, fontSize: 12)),
              ],
            ],
          ],
          if (_vehicle != null) ...[
            const SizedBox(height: 12),
            Text(l10n.bookingRebookDriver, style: const TextStyle(fontWeight: FontWeight.w600)),
            const SizedBox(height: 6),
            if (_driverId != null)
              Chip(
                label: Text(_driverName ?? ''),
                onDeleted: () => setState(() { _driverId = null; _driverName = null; }),
              )
            else ...[
              Text(l10n.bookingRebookDriverHint, style: const TextStyle(fontSize: 12)),
              const SizedBox(height: 6),
              Row(children: [
                Expanded(child: TextField(
                  controller: _driverCtrl,
                  decoration: const InputDecoration(border: OutlineInputBorder(), isDense: true),
                )),
                const SizedBox(width: 8),
                OutlinedButton(onPressed: _searchDriver, child: Text(l10n.bookingRebookFind)),
              ]),
              for (final u in _driverResults)
                ListTile(
                  dense: true,
                  title: Text(u['name'] as String? ?? ''),
                  subtitle: Text(u['phone'] as String? ?? ''),
                  onTap: () => setState(() {
                    _driverId = u['user_id'] as String?;
                    _driverName = u['name'] as String?;
                    _driverResults = [];
                  }),
                ),
            ],
            const SizedBox(height: 12),
            Text(l10n.bookingRebookAmount, style: const TextStyle(fontWeight: FontWeight.w600)),
            const SizedBox(height: 6),
            TextField(
              controller: _amountCtrl,
              keyboardType: const TextInputType.numberWithOptions(decimal: true),
              inputFormatters: [bookingAmountFormatter],
              onChanged: (_) => setState(() {}),
              decoration: InputDecoration(
                border: const OutlineInputBorder(), isDense: true, prefixText: '₹ ',
                errorText: _amountCtrl.text.trim().isNotEmpty && !validBookingAmount(_amountCtrl.text)
                    ? l10n.bookingAmountRange : null),
            ),
            const SizedBox(height: 12),
            Text(l10n.bookingDateOptional, style: const TextStyle(fontWeight: FontWeight.w600)),
            const SizedBox(height: 6),
            Row(children: [
              Expanded(child: OutlinedButton.icon(
                icon: const Icon(Icons.event, size: 18),
                label: Text(_bookingDate == null ? l10n.bookingDateNow : fmtDateTime(_bookingDate!)),
                onPressed: () async {
                  final d = await pickDateTime(context, initial: _bookingDate, first: tripDate(widget.trip),
                      last: DateTime.now());
                  if (d != null && mounted) setState(() => _bookingDate = d);
                },
              )),
              if (_bookingDate != null)
                IconButton(icon: const Icon(Icons.close), tooltip: l10n.bookingDateNow,
                    onPressed: () => setState(() => _bookingDate = null)),
            ]),
            const SizedBox(height: 4),
            Text(l10n.bookingDateHint, style: const TextStyle(fontSize: 12, color: Color(0xFF5F6B7A))),
          ],
          if (_error != null) ...[
            const SizedBox(height: 12),
            Text(_error!, style: const TextStyle(color: _danger)),
          ],
          const SizedBox(height: 20),
          FilledButton(
            onPressed: _ready && !_busy ? _book : null,
            child: _busy
                ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                : Text(l10n.bookingRebookYes),
          ),
        ]),
      ),
    );
  }
}


// ── Booking settings (RR web's CSR "booking controls", user 2026-12-01) ─────────────────────────────────────────────

/// RR web's Booking settings dialog: the "POD expected payment date" (not before the booking). RR web's "allow bonus"
/// switch is not in our app for now (user 2026-12-01). Returns true when saved.
Future<bool> runBookingSettings(BuildContext context, WidgetRef ref, TripModel trip) async {
  final l10n = AppLocalizations.of(context);
  Map<String, dynamic>? data;
  try {
    final r = await runRrAction(context, ref, () => ref.read(dioProvider).get('/api/rr/booking-settings/${trip.id}'));
    data = Map<String, dynamic>.from(r.data as Map);
  } catch (e) {
    if (context.mounted) _snack(context, _errorText(e, l10n), ok: false);
    return false;
  }
  if (!context.mounted) return false;
  final saved = await showDialog<bool>(
    context: context,
    barrierDismissible: false,
    builder: (_) => _BookingSettingsDialog(trip: trip, data: data!),
  );
  return saved == true;
}

class _BookingSettingsDialog extends ConsumerStatefulWidget {
  final TripModel trip;
  final Map<String, dynamic> data;
  const _BookingSettingsDialog({required this.trip, required this.data});

  @override
  ConsumerState<_BookingSettingsDialog> createState() => _BookingSettingsDialogState();
}

class _BookingSettingsDialogState extends ConsumerState<_BookingSettingsDialog> {
  // RR web's "allow bonus" switch - COMMENTED OUT, not in our app for now (user 2026-12-01; md section 13b)
  // late bool _bonus = widget.data['allow_bonus_calculation'] == true;
  late DateTime? _eta = DateTime.tryParse(widget.data['estimated_delivery_date'] as String? ?? '')?.toLocal();
  late final DateTime? _booked = DateTime.tryParse(widget.data['booked_at'] as String? ?? '')?.toLocal();
  bool _busy = false;
  String? _error;

  Future<void> _save() async {
    setState(() { _busy = true; _error = null; });
    try {
      await runRrAction(context, ref, () => ref.read(dioProvider).patch('/api/rr/booking-settings/${widget.trip.id}',
          data: {
            // 'allow_bonus_calculation': _bonus,   // COMMENTED OUT for now
            'estimated_delivery_date': _eta?.toUtc().toIso8601String(),
          }));
      if (!mounted) return;
      _snack(context, AppLocalizations.of(context).bookingSettingsSaved);
      Navigator.pop(context, true);
    } catch (e) {
      if (mounted) setState(() { _busy = false; _error = _errorText(e, AppLocalizations.of(context)); });
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return AlertDialog(
      title: Text(l10n.bookingSettingsTitle),
      content: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
        // "allow bonus" COMMENTED OUT for now (user 2026-12-01)
        // SwitchListTile(
        //   contentPadding: EdgeInsets.zero,
        //   title: Text(l10n.bookingSettingsBonus),
        //   value: _bonus,
        //   onChanged: _busy ? null : (v) => setState(() => _bonus = v),
        // ),
        // const SizedBox(height: 8),
        Text(l10n.bookingSettingsPodDate, style: const TextStyle(fontWeight: FontWeight.w600)),
        const SizedBox(height: 6),
        OutlinedButton.icon(
          icon: const Icon(Icons.event, size: 18),
          label: Text(_eta == null ? l10n.bookingSettingsPick : fmtDateTime(_eta!)),
          onPressed: _busy ? null : () async {
            final d = await pickDateTime(context, initial: _eta, first: _booked);
            if (d != null && mounted) setState(() => _eta = d);
          },
        ),
        if (_error != null) ...[
          const SizedBox(height: 10),
          Text(_error!, style: const TextStyle(color: _danger)),
        ],
      ]),
      actions: [
        TextButton(onPressed: _busy ? null : () => Navigator.pop(context, false), child: Text(l10n.commonCancel)),
        FilledButton(onPressed: _busy ? null : _save, child: Text(l10n.commonSave)),
      ],
    );
  }
}


// ── Edit vehicle provider (RR web's CSR edit after booking; RR lets only a CSR login save) ───────────────────────────

Future<bool> runEditProvider(BuildContext context, WidgetRef ref, TripModel trip) async {
  final done = await Navigator.of(context).push<bool>(MaterialPageRoute(
    fullscreenDialog: true,
    builder: (_) => EditVehicleProviderScreen(trip: trip),
  ));
  return done == true;
}

/// RR web's Edit Vehicle Provider: provider = a person OR a company (searched across RR), the truck (RC), booking date
/// (required) and booking amount (required, 0 or more). Pre-filled with RR's booked values.
class EditVehicleProviderScreen extends ConsumerStatefulWidget {
  final TripModel trip;
  const EditVehicleProviderScreen({super.key, required this.trip});

  @override
  ConsumerState<EditVehicleProviderScreen> createState() => _EditVehicleProviderScreenState();
}

class _EditVehicleProviderScreenState extends ConsumerState<EditVehicleProviderScreen> {
  final _providerCtrl = TextEditingController();
  final _rcCtrl = TextEditingController();
  final _amountCtrl = TextEditingController();
  bool _isCompany = true;
  Map<String, dynamic>? _user;        // {user_id, name, phone}
  Map<String, dynamic>? _company;     // {company_id, name}
  Map<String, dynamic>? _vehicle;     // {vehicle_id, rc_number}
  DateTime? _date;
  List<Map<String, dynamic>> _results = [];
  List<Map<String, dynamic>> _rcResults = [];
  bool _loading = true;
  bool _busy = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  @override
  void dispose() {
    _providerCtrl.dispose();
    _rcCtrl.dispose();
    _amountCtrl.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final r = await runRrAction(context, ref, () => ref.read(dioProvider).get('/api/rr/booked-vehicle/${widget.trip.id}'));
      final d = Map<String, dynamic>.from(r.data as Map);
      if (!mounted) return;
      setState(() {
        final c = d['provider_company'] as Map?;
        final u = d['provider_user'] as Map?;
        if (c != null) {
          _isCompany = true;
          _company = {'company_id': c['rr_company_id'], 'name': c['name']};
        } else if (u != null) {
          _isCompany = false;
          _user = {'user_id': u['user_id'], 'name': u['name'], 'phone': u['phone']};
        }
        final v = d['vehicle'] as Map?;
        if (v != null) _vehicle = {'vehicle_id': v['rr_vehicle_id'], 'rc_number': v['vehicle_number']};
        _date = DateTime.tryParse(d['booking_date'] as String? ?? '')?.toLocal();
        final a = d['booking_amount'];
        _amountCtrl.text = a == null ? '' : (a is num && a == a.roundToDouble() ? a.toInt().toString() : '$a');
        _loading = false;
      });
    } catch (e) {
      if (mounted) setState(() { _loading = false; _error = _errorText(e, AppLocalizations.of(context)); });
    }
  }

  Future<void> _search() async {
    final q = _providerCtrl.text.trim();
    if (q.isEmpty) return;
    final api = ref.read(rrSyncApiProvider);
    try {
      final list = await runRrAction(context, ref, () => _isCompany ? api.searchRrCompanies(q) : api.searchRrUsers(q));
      if (mounted) setState(() => _results = list);
    } catch (e) {
      if (mounted) setState(() => _error = _errorText(e, AppLocalizations.of(context)));
    }
  }

  Future<void> _searchRc() async {
    final q = _rcCtrl.text.trim();
    if (q.isEmpty) return;
    try {
      final list = await runRrAction(context, ref, () => ref.read(rrSyncApiProvider).searchVehiclesByRc(q));
      if (mounted) setState(() => _rcResults = list);
    } catch (e) {
      if (mounted) setState(() => _error = _errorText(e, AppLocalizations.of(context)));
    }
  }

  bool get _amountOk {
    final t = _amountCtrl.text.trim();
    return double.tryParse(t) != null && RegExp(r'^\d+(\.\d{1,5})?$').hasMatch(t);   // RR web: required, min 0
  }

  bool get _ready => (_isCompany ? _company != null : _user != null) && _date != null && _amountOk;

  Future<void> _save() async {
    final l10n = AppLocalizations.of(context);
    setState(() { _busy = true; _error = null; });
    try {
      await runRrAction(context, ref, () => ref.read(dioProvider).post('/api/rr/edit-vehicle-provider/${widget.trip.id}', data: {
            if (_isCompany) 'vehicle_provider_company_id': _company!['company_id']
            else 'vehicle_provider_user_id': _user!['user_id'],
            if (_vehicle != null) 'rr_vehicle_id': _vehicle!['vehicle_id'],
            if (_vehicle != null) 'vehicle_number': _vehicle!['rc_number'],
            'booking_date': _date!.toUtc().toIso8601String(),
            'booking_amount': double.parse(_amountCtrl.text.trim()),
          }));
      if (!mounted) return;
      _snack(context, l10n.editProviderSaved);
      Navigator.pop(context, true);
    } catch (e) {
      if (mounted) setState(() { _busy = false; _error = _errorText(e, l10n); });
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    const bold = TextStyle(fontWeight: FontWeight.w600);
    final Object? chosen = _isCompany ? (_company == null ? null : _company!['name']) : (_user == null ? null : '${_user!['name'] ?? ''} ${_user!['phone'] ?? ''}');
    return Scaffold(
      appBar: AppBar(title: Text(l10n.editProviderTitle)),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : AbsorbPointer(
              absorbing: _busy,
              child: ListView(padding: const EdgeInsets.all(16), children: [
                Container(
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(color: const Color(0xFFE3F2FD), borderRadius: BorderRadius.circular(8)),
                  child: Text(l10n.editProviderIntro(widget.trip.rrTripNumber ?? widget.trip.tripNumber),
                      style: const TextStyle(fontSize: 13)),
                ),
                const SizedBox(height: 16),
                SegmentedButton<bool>(
                  segments: [
                    ButtonSegment(value: true, label: Text(l10n.editProviderCompany)),
                    ButtonSegment(value: false, label: Text(l10n.editProviderPerson)),
                  ],
                  selected: {_isCompany},
                  onSelectionChanged: (v) => setState(() { _isCompany = v.first; _results = []; _providerCtrl.clear(); }),
                ),
                const SizedBox(height: 12),
                Text(_isCompany ? l10n.editProviderCompanyLabel : l10n.editProviderUserLabel, style: bold),
                const SizedBox(height: 6),
                if (chosen != null)
                  Chip(label: Text(chosen.toString().trim()),
                      onDeleted: () => setState(() { if (_isCompany) { _company = null; } else { _user = null; } }))
                else ...[
                  Row(children: [
                    Expanded(child: TextField(
                      controller: _providerCtrl,
                      keyboardType: _isCompany ? TextInputType.text : TextInputType.phone,
                      decoration: const InputDecoration(border: OutlineInputBorder(), isDense: true),
                    )),
                    const SizedBox(width: 8),
                    OutlinedButton(onPressed: _search, child: Text(l10n.bookingRebookFind)),
                  ]),
                  for (final p in _results)
                    ListTile(
                      dense: true,
                      title: Text(p['name'] as String? ?? ''),
                      subtitle: _isCompany ? null : Text(p['phone'] as String? ?? ''),
                      onTap: () => setState(() {
                        if (_isCompany) { _company = p; } else { _user = p; }
                        _results = [];
                      }),
                    ),
                  Text(l10n.editProviderOneRequired, style: const TextStyle(fontSize: 12, color: _danger)),
                ],
                const SizedBox(height: 12),
                Text(l10n.editProviderVehicle, style: bold),
                const SizedBox(height: 6),
                if (_vehicle != null)
                  Chip(label: Text('${_vehicle!['rc_number'] ?? ''}'), onDeleted: () => setState(() => _vehicle = null))
                else ...[
                  Row(children: [
                    Expanded(child: TextField(
                      controller: _rcCtrl,
                      textCapitalization: TextCapitalization.characters,
                      decoration: const InputDecoration(border: OutlineInputBorder(), isDense: true),
                    )),
                    const SizedBox(width: 8),
                    OutlinedButton(onPressed: _searchRc, child: Text(l10n.bookingRebookFind)),
                  ]),
                  for (final v in _rcResults)
                    ListTile(
                      dense: true,
                      title: Text(v['rc_number'] as String? ?? ''),
                      onTap: () => setState(() { _vehicle = v; _rcResults = []; }),
                    ),
                ],
                const SizedBox(height: 12),
                Text(l10n.editProviderDate, style: bold),
                const SizedBox(height: 6),
                OutlinedButton.icon(
                  icon: const Icon(Icons.event, size: 18),
                  label: Text(_date == null ? l10n.bookingSettingsPick : fmtDateTime(_date!)),
                  onPressed: () async {
                    final d = await pickDateTime(context, initial: _date);
                    if (d != null && mounted) setState(() => _date = d);
                  },
                ),
                const SizedBox(height: 12),
                Text(l10n.bookingRebookAmount, style: bold),
                const SizedBox(height: 6),
                TextField(
                  controller: _amountCtrl,
                  keyboardType: const TextInputType.numberWithOptions(decimal: true),
                  inputFormatters: [FilteringTextInputFormatter.allow(RegExp(r'^\d{0,9}(\.\d{0,5})?'))],
                  onChanged: (_) => setState(() {}),
                  decoration: InputDecoration(
                    border: const OutlineInputBorder(), isDense: true, prefixText: '₹ ',
                    errorText: _amountOk ? null : l10n.editProviderAmountRule),
                ),
                const SizedBox(height: 12),
                Text(l10n.editProviderCsrNote, style: const TextStyle(fontSize: 12, color: Color(0xFF5F6B7A))),
                if (_error != null) ...[
                  const SizedBox(height: 12),
                  Text(_error!, style: const TextStyle(color: _danger)),
                ],
                const SizedBox(height: 20),
                FilledButton(
                  onPressed: _ready && !_busy ? _save : null,
                  child: _busy
                      ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                      : Text(l10n.commonSave),
                ),
              ]),
            ),
    );
  }
}
