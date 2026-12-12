import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:google_fonts/google_fonts.dart';

import 'package:fleet_management/l10n/app_localizations.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/rr_quick_add/add_market_vehicle_screen.dart';
import 'package:fleet_management/presentation/widgets/rr_login_dialog.dart';
import 'package:fleet_management/providers/rr_sync_provider.dart';

String _errorMessage(Object e, String fallback) {
  if (e is DioException) {
    final detail = e.response?.data is Map ? (e.response?.data as Map)['detail'] : null;
    if (detail is String) return detail;
    if (detail is List && detail.isNotEmpty) return detail.first.toString();
  }
  return fallback;
}

// RR-blue for header/brand surfaces (matches the RR-ops dashboard this
// screen is opened from) — no orange CTA needed here since the review
// dialog's own actions are already color-coded green (Approve) / red
// (Reject).
const _rrBlue = Color(0xFF1B6CA8);
const _secondary = Color(0xFF546067);
const _onSurface = Color(0xFF191C1E);
const _success = Color(0xFF2E7D32);
const _error = Color(0xFFBA1A1A);
const _border = Color(0xFFECEEF0);

TextStyle _manrope({double size = 14, FontWeight weight = FontWeight.w700, Color color = _onSurface}) =>
    GoogleFonts.manrope(fontSize: size, fontWeight: weight, color: color);
TextStyle _inter({double size = 13, FontWeight weight = FontWeight.w400, Color color = _secondary}) =>
    GoogleFonts.inter(fontSize: size, fontWeight: weight, color: color);

String _fmtDateTime(dynamic iso) {
  if (iso == null) return '';
  final naive = DateTime.tryParse(iso as String);
  if (naive == null) return iso;
  // RR echoes datetime fields back with no timezone marker (Eve's DATE_FORMAT
  // has no offset token), but the value IS true UTC (we send it that way,
  // and RR stores whatever it's sent literally) — DateTime.tryParse alone
  // would misread these digits as already-local. Re-anchor as UTC first,
  // then convert to the device's local time for display.
  final utc = DateTime.utc(naive.year, naive.month, naive.day, naive.hour, naive.minute, naive.second);
  final dt = utc.toLocal();
  final d = dt.day.toString().padLeft(2, '0');
  final m = dt.month.toString().padLeft(2, '0');
  final hh = dt.hour.toString().padLeft(2, '0');
  final mm = dt.minute.toString().padLeft(2, '0');
  return '$d/$m/${dt.year} $hh:$mm';
}

/// RR web's Market Vehicles table (user, 2026-11-28): every vehicle hire, any status, with a status filter, the
/// requested / approved / termination dates and the owner / contractor as RR web shows them. A Requested or Rejected
/// hire opens RR web's Review dialog (Approve / Reject - RR approves a Rejected one too); an Approved or Rejected hire
/// can be Terminated. RR decides every action and its message is shown (follow RR fully, user 2026-12-01;
/// md/RR_VEHICLE_OWNERSHIP_AND_HIRE.md section 12, R3 / R5 / R6). RR itself lets Admin / CSR / CSR Supervisor sessions
/// act on any company's hire, so nothing is restricted here.
class VehicleHireRequestsScreen extends ConsumerStatefulWidget {
  const VehicleHireRequestsScreen({super.key});

  @override
  ConsumerState<VehicleHireRequestsScreen> createState() => _VehicleHireRequestsScreenState();
}

class _VehicleHireRequestsScreenState extends ConsumerState<VehicleHireRequestsScreen> {
  // RR web's filter, in its order; "Expired" is offered by RR web but never set by RR (always empty) - kept as RR web.
  static const _statuses = ['All', 'Requested', 'Approved', 'Expired', 'Rejected', 'Terminated'];
  List<Map<String, dynamic>> _items = [];
  String _status = 'All';
  bool _loading = true;
  String? _errorMsg;
  String? _actingOnId;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  Future<void> _load() async {
    final l10n = AppLocalizations.of(context);
    setState(() { _loading = true; _errorMsg = null; });
    try {
      final items = await runRrAction(context, ref, () => ref.read(rrSyncApiProvider).getVehicleHireRequests(status: _status));
      if (!mounted) return;
      setState(() { _items = items; _loading = false; });
    } catch (e) {
      if (!mounted) return;
      setState(() { _loading = false; _errorMsg = l10n.rrQuickAddHireLoadFailed; });
    }
  }

  Future<void> _openReviewDialog(Map<String, dynamic> item) async {
    final result = await showDialog<_ReviewResult>(
      context: context,
      builder: (_) => _ReviewRequestDialog(item: item),
    );
    if (result == null) return;
    await _submitReview(item, result.status, start: result.start, end: result.end);
  }

  String _statusLabel(String status, AppLocalizations l10n) {
    switch (status) {
      case 'All':        return l10n.rrHireFilterAll;
      case 'Requested':  return l10n.rrQuickAddStatusRequested;
      case 'Approved':   return l10n.rrQuickAddStatusApproved;
      case 'Expired':    return l10n.rrQuickAddStatusExpired;
      case 'Rejected':   return l10n.rrQuickAddStatusRejected;
      case 'Terminated': return l10n.rrQuickAddStatusTerminated;
      default:           return status;
    }
  }

  Color _statusColor(String status) => switch (status) {
        'Approved' => _success,
        'Rejected' || 'Terminated' => _error,
        _ => _rrBlue,
      };

  Future<void> _terminate(Map<String, dynamic> item) async {
    final l10n = AppLocalizations.of(context);
    final now = DateTime.now();
    final picked = await showDatePicker(
      context: context,
      initialDate: now,
      firstDate: now.subtract(const Duration(days: 365)),
      lastDate: now.add(const Duration(days: 365)),
      helpText: l10n.rrHireTerminationDate,
    );
    if (picked == null || !mounted) return;
    final marketVehicleId = item['market_vehicle_id'] as String;
    setState(() => _actingOnId = marketVehicleId);
    try {
      await runRrAction(context, ref, () => ref.read(rrSyncApiProvider).terminateVehicleHireRequest(
            marketVehicleId: marketVehicleId,
            // RR stores the clock digits it gets as UTC (see the review below)
            terminationDate: picked.toUtc().toIso8601String(),
          ));
      if (!mounted) return;
      setState(() => _actingOnId = null);
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text(l10n.rrHireTerminated, style: _inter(size: 13, color: Colors.white)),
        backgroundColor: _secondary,
        behavior: SnackBarBehavior.floating,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
      ));
      await _load();
    } catch (e) {
      if (!mounted) return;
      setState(() => _actingOnId = null);
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text(_errorMessage(e, l10n.rrQuickAddActionFailed), style: _inter(size: 13, color: Colors.white)),
        backgroundColor: _error,
        behavior: SnackBarBehavior.floating,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
      ));
    }
  }

  Future<void> _submitReview(Map<String, dynamic> item, String status, {DateTime? start, DateTime? end}) async {
    final l10n = AppLocalizations.of(context);
    final marketVehicleId = item['market_vehicle_id'] as String;
    setState(() => _actingOnId = marketVehicleId);
    try {
      await runRrAction(context, ref, () => ref.read(rrSyncApiProvider).reviewVehicleHireRequest(
            marketVehicleId: marketVehicleId,
            status: status,
            // RR stores whatever clock digits it's sent as literal UTC (no
            // conversion on its side) — .toUtc() here is required, not
            // cosmetic, or an IST pick lands 5:30h off in RR's DB.
            approvedStartDate: start?.toUtc().toIso8601String(),
            approvedEndDate: end?.toUtc().toIso8601String(),
          ));
      if (!mounted) return;
      setState(() => _actingOnId = null);
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text(status == 'Approved' ? l10n.rrQuickAddHireApproved : l10n.rrQuickAddHireRejected,
            style: _inter(size: 13, color: Colors.white)),
        backgroundColor: status == 'Approved' ? _success : _secondary,
        behavior: SnackBarBehavior.floating,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
      ));
      await _load();
    } catch (e) {
      if (!mounted) return;
      setState(() => _actingOnId = null);
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text(_errorMessage(e, l10n.rrQuickAddActionFailed), style: _inter(size: 13, color: Colors.white)),
        backgroundColor: _error,
        behavior: SnackBarBehavior.floating,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
      ));
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return Scaffold(
      appBar: AppBar(
        title: Text(l10n.rrQuickAddHireTitle, style: _manrope(size: 17, color: Colors.white)),
        backgroundColor: _rrBlue,
      ),
      // Truck hire screen (RR records): hiring a truck lives beside the hire list; the list reloads on return.
      floatingActionButton: FloatingActionButton.extended(
        onPressed: () async {
          await Navigator.of(context).push(MaterialPageRoute(builder: (_) => const AddMarketVehicleScreen()));
          if (mounted) _load();
        },
        backgroundColor: const Color(0xFFFF6B00),
        foregroundColor: Colors.white,
        icon: const Icon(Icons.storefront_outlined),
        label: Text(l10n.lpDashHireTruck, style: _manrope(size: 14, color: Colors.white)),
      ),
      body: Column(
        children: [
          SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            padding: const EdgeInsets.fromLTRB(16, 12, 16, 4),
            child: Row(children: [
              for (final st in _statuses)
                Padding(
                  padding: const EdgeInsets.only(right: 8),
                  child: ChoiceChip(
                    label: Text(_statusLabel(st, l10n)),
                    selected: _status == st,
                    onSelected: _loading ? null : (_) { setState(() => _status = st); _load(); },
                  ),
                ),
            ]),
          ),
          Expanded(child: _buildList(l10n)),
        ],
      ),
    );
  }

  Widget _buildList(AppLocalizations l10n) {
    if (_loading) return const Center(child: CircularProgressIndicator());
    if (_errorMsg != null) return Center(child: Text(_errorMsg!, style: _inter(size: 13)));
    if (_items.isEmpty) return Center(child: Text(l10n.rrHireListEmpty, style: _inter(size: 14)));
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView.separated(
        padding: const EdgeInsets.fromLTRB(16, 16, 16, 96),   // room above the Hire Truck button
        itemCount: _items.length,
        separatorBuilder: (_, __) => const SizedBox(height: 12),
        itemBuilder: (context, i) {
          final item = _items[i];
          final status = item['status'] as String? ?? '';
          final acting = _actingOnId == item['market_vehicle_id'];
          final canReview = status == 'Requested' || status == 'Rejected';   // RR approves a Rejected hire (R3)
          final vehicle = [item['vehicle_number'], item['vehicle_model']]
              .where((v) => v != null && v.toString().isNotEmpty)
              .join(' | ');
          return InkWell(
            onTap: acting || !canReview ? null : () => _openReviewDialog(item),
            borderRadius: BorderRadius.circular(12),
            child: Container(
              padding: const EdgeInsets.all(14),
              decoration: BoxDecoration(
                border: Border.all(color: _border),
                borderRadius: BorderRadius.circular(12),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Expanded(child: Text(l10n.rrQuickAddVehicleLine(vehicle), style: _manrope(size: 14))),
                      Container(
                        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                        decoration: BoxDecoration(
                          color: _statusColor(status).withValues(alpha: 0.1),
                          borderRadius: BorderRadius.circular(20),
                        ),
                        child: Text(_statusLabel(status, l10n),
                            style: _inter(size: 11, weight: FontWeight.w600, color: _statusColor(status))),
                      ),
                      if (acting) ...[
                        const SizedBox(width: 8),
                        const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2)),
                      ] else if (canReview)
                        const Icon(Icons.chevron_right, color: _secondary),
                    ],
                  ),
                  const SizedBox(height: 4),
                  Text(l10n.rrQuickAddOwnerLine('${item['owner_label'] ?? item['owner_name'] ?? '—'}'), style: _inter(size: 13)),
                  const SizedBox(height: 2),
                  Text(l10n.rrQuickAddContractorLine('${item['hirer_label'] ?? item['hirer_name'] ?? '—'}'), style: _inter(size: 13)),
                  if (item['requested_start_date'] != null) ...[
                    const SizedBox(height: 4),
                    Text(
                      l10n.rrQuickAddRequestedRangeArrow(_fmtDateTime(item['requested_start_date']), _fmtDateTime(item['requested_end_date'])),
                      style: _inter(size: 12),
                    ),
                  ],
                  if (item['approved_start_date'] != null) ...[
                    const SizedBox(height: 2),
                    Text(
                      l10n.rrQuickAddApprovedRange(_fmtDateTime(item['approved_start_date']), _fmtDateTime(item['approved_end_date'])),
                      style: _inter(size: 12),
                    ),
                  ],
                  if (item['termination_date'] != null) ...[
                    const SizedBox(height: 2),
                    Text(l10n.rrQuickAddTerminatedLine(_fmtDateTime(item['termination_date'])), style: _inter(size: 12)),
                  ],
                  if (status == 'Approved' || status == 'Rejected') ...[   // RR terminates a Rejected hire too (R5)
                    const SizedBox(height: 8),
                    Align(
                      alignment: Alignment.centerRight,
                      child: OutlinedButton.icon(
                        onPressed: acting ? null : () => _terminate(item),
                        icon: const Icon(Icons.block, size: 16, color: _error),
                        label: Text(l10n.rrHireTerminate, style: _inter(size: 13, weight: FontWeight.w600, color: _error)),
                      ),
                    ),
                  ],
                ],
              ),
            ),
          );
        },
      ),
    );
  }
}

class _ReviewResult {
  final String status;
  final DateTime? start;
  final DateTime? end;
  _ReviewResult(this.status, {this.start, this.end});
}

/// Mirrors RR web's Review Market Vehicle Request dialog: a read-only
/// "Request Information" recap (Hire Person / Vehicle Detail / Request Time
/// Period), an Approve/Reject radio choice, and — only when Approve is
/// selected — the approved start/end date fields RR requires for approval.
class _ReviewRequestDialog extends StatefulWidget {
  final Map<String, dynamic> item;
  const _ReviewRequestDialog({required this.item});

  @override
  State<_ReviewRequestDialog> createState() => _ReviewRequestDialogState();
}

class _ReviewRequestDialogState extends State<_ReviewRequestDialog> {
  String _decision = 'Approved';
  DateTime? _start;
  DateTime? _end;

  /// RR web's review dialog (approve-market-vehicle-request, test + prod; user 2026-12-01: follow RR fully): the
  /// approved start / end are date AND time, required, with no limits (past dates and an end before the start are
  /// allowed - gap H8), and pre-filled with the hire's approved dates when it has them.
  @override
  void initState() {
    super.initState();
    _start = _rrLocal(widget.item['approved_start_date']);
    _end = _rrLocal(widget.item['approved_end_date']);
  }

  /// RR's naive UTC digits -> the device's local time (see _fmtDateTime).
  static DateTime? _rrLocal(dynamic iso) {
    final naive = iso is String ? DateTime.tryParse(iso) : null;
    if (naive == null) return null;
    return DateTime.utc(naive.year, naive.month, naive.day, naive.hour, naive.minute, naive.second).toLocal();
  }

  Future<void> _pickDate({required bool isStart}) async {
    final l10n = AppLocalizations.of(context);
    final now = DateTime.now();
    final initial = isStart ? (_start ?? now) : (_end ?? (_start ?? now).add(const Duration(days: 7)));
    final picked = await showDatePicker(
      context: context,
      initialDate: initial,
      firstDate: DateTime(2000),
      lastDate: DateTime(2100),
      helpText: isStart ? l10n.rrQuickAddApprovedStartDate : l10n.rrQuickAddApprovedEndDate,
    );
    if (picked == null || !mounted) return;
    final time = await showTimePicker(context: context, initialTime: TimeOfDay.fromDateTime(initial));
    if (time == null) return;
    final combined = DateTime(picked.year, picked.month, picked.day, time.hour, time.minute);
    setState(() {
      if (isStart) {
        _start = combined;
      } else {
        _end = combined;
      }
    });
  }

  String _fmtPicked(DateTime? d) => d == null
      ? AppLocalizations.of(context).driverOnboardSelectDate
      : '${d.day.toString().padLeft(2, '0')}/${d.month.toString().padLeft(2, '0')}/${d.year} '
          '${d.hour.toString().padLeft(2, '0')}:${d.minute.toString().padLeft(2, '0')}';

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final item = widget.item;
    final vehicleDetail = [item['vehicle_model'], item['vehicle_number']]
        .where((v) => v != null && (v as String).isNotEmpty)
        .join(' | ');
    final canSubmit = _decision == 'Rejected' || (_start != null && _end != null);

    return AlertDialog(
      title: Text(l10n.rrQuickAddReviewTitle, style: _manrope(size: 16)),
      content: SingleChildScrollView(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(l10n.rrQuickAddRequestInfo, style: _manrope(size: 12, color: _rrBlue)),
            const SizedBox(height: 10),
            _InfoRow(label: l10n.rrQuickAddHirePerson, value: (item['hirer_name'] as String?) ?? '—'),
            const SizedBox(height: 6),
            _InfoRow(label: l10n.rrQuickAddVehicleDetail, value: vehicleDetail.isEmpty ? '—' : vehicleDetail),
            const SizedBox(height: 6),
            _InfoRow(
              label: l10n.rrQuickAddRequestTimePeriod,
              value: item['requested_start_date'] == null && item['requested_end_date'] == null
                  ? l10n.rrQuickAddNotSet
                  : l10n.rrQuickAddDateRangeTo(
                      item['requested_start_date'] == null ? '—' : _fmtDateTime(item['requested_start_date']),
                      item['requested_end_date'] == null ? '—' : _fmtDateTime(item['requested_end_date'])),
            ),
            const Divider(height: 24),
            RadioListTile<String>(
              contentPadding: EdgeInsets.zero,
              value: 'Approved',
              groupValue: _decision,
              activeColor: _success,
              title: Text(l10n.rrQuickAddApprove, style: _inter(size: 14, weight: FontWeight.w600)),
              onChanged: (v) => setState(() => _decision = v ?? 'Approved'),
            ),
            RadioListTile<String>(
              contentPadding: EdgeInsets.zero,
              value: 'Rejected',
              groupValue: _decision,
              activeColor: _error,
              title: Text(l10n.rrQuickAddReject, style: _inter(size: 14, weight: FontWeight.w600)),
              onChanged: (v) => setState(() => _decision = v ?? 'Approved'),
            ),
            if (_decision == 'Approved') ...[
              const SizedBox(height: 8),
              // one under the other: side by side, a date + time wrapped onto three lines (phone 2026-12-12)
              SizedBox(
                width: double.infinity,
                child: OutlinedButton(
                  onPressed: () => _pickDate(isStart: true),
                  child: Text(l10n.rrQuickAddStartLine(_fmtPicked(_start)), style: _inter(size: 13)),
                ),
              ),
              const SizedBox(height: 10),
              SizedBox(
                width: double.infinity,
                child: OutlinedButton(
                  onPressed: () => _pickDate(isStart: false),
                  child: Text(l10n.rrQuickAddEndLine(_fmtPicked(_end)), style: _inter(size: 13)),
                ),
              ),
            ],
          ],
        ),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context), child: Text(l10n.commonCancel)),
        ElevatedButton(
          onPressed: canSubmit
              ? () => Navigator.pop(
                    context,
                    _ReviewResult(_decision, start: _start, end: _end),
                  )
              : null,
          style: ElevatedButton.styleFrom(
            backgroundColor: _decision == 'Approved' ? _success : _error,
            foregroundColor: Colors.white,
          ),
          child: Text(l10n.commonSubmit),
        ),
      ],
    );
  }
}

class _InfoRow extends StatelessWidget {
  final String label;
  final String value;
  const _InfoRow({required this.label, required this.value});

  @override
  Widget build(BuildContext context) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        SizedBox(width: 130, child: Text(label, style: _inter(size: 12, weight: FontWeight.w600))),
        const Text(': '),
        Expanded(child: Text(value, style: _inter(size: 13, color: _onSurface))),
      ],
    );
  }
}
