import 'package:flutter/material.dart';
import 'package:fleet_management/core/utils/search_input_formatters.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:google_fonts/google_fonts.dart';

import 'package:fleet_management/l10n/app_localizations.dart';
import 'package:fleet_management/presentation/widgets/rr_login_dialog.dart';
import 'package:fleet_management/presentation/widgets/rr_search_field.dart';
import 'package:fleet_management/providers/rr_sync_provider.dart';

// RR-blue for header/brand/section-label surfaces (matches the RR-ops
// dashboard this screen is opened from), orange reserved for the primary
// Submit CTA — same blue+orange split used across the rest of the RR-ops
// UI, instead of this screen being all-orange on its own.
const _rrBlue = Color(0xFF1B6CA8);
const _accent = Color(0xFFFF6B00);
const _secondary = Color(0xFF546067);
const _onSurface = Color(0xFF191C1E);
const _success = Color(0xFF2E7D32);
const _error = Color(0xFFBA1A1A);
const _border = Color(0xFFECEEF0);

TextStyle _manrope({double size = 14, FontWeight weight = FontWeight.w700, Color color = _onSurface}) =>
    GoogleFonts.manrope(fontSize: size, fontWeight: weight, color: color);
TextStyle _inter({double size = 13, FontWeight weight = FontWeight.w400, Color color = _secondary}) =>
    GoogleFonts.inter(fontSize: size, fontWeight: weight, color: color);

String _fmtHistoryDateTime(dynamic iso) {
  if (iso == null) return '';
  final naive = DateTime.tryParse(iso as String);
  if (naive == null) return iso;
  // RR echoes datetime fields back with no timezone marker but the value IS
  // true UTC — re-anchor as UTC first, then convert to local for display
  // (same fix already applied in vehicle_hire_requests_screen.dart).
  final utc = DateTime.utc(naive.year, naive.month, naive.day, naive.hour, naive.minute, naive.second);
  final dt = utc.toLocal();
  final d = dt.day.toString().padLeft(2, '0');
  final m = dt.month.toString().padLeft(2, '0');
  return '$d/$m/${dt.year}';
}

String _historyStatusLabel(AppLocalizations l10n, String status) {
  switch (status) {
    case 'Requested': return l10n.rrQuickAddStatusRequested;
    case 'Approved': return l10n.rrQuickAddStatusApproved;
    case 'Rejected': return l10n.rrQuickAddStatusRejected;
    case 'Terminated': return l10n.rrQuickAddStatusTerminated;
    default: return status;
  }
}

Color _historyStatusColor(String status) {
  switch (status) {
    case 'Approved': return _success;
    case 'Rejected':
    case 'Terminated': return _error;
    default: return _rrBlue; // Requested
  }
}

/// Requester side of RR's vehicle-hire marketplace — mirrors RR web's "Hire
/// Market Vehicle" dialog (hire-market-vehicle.component.html) field for
/// field: Vehicle Hire Person, then a Lender Detail section (Vehicle Owner +
/// Lender Vehicles), then a Hiring Request Date range, then Submit. Both
/// Hire Person and Vehicle Owner are independent search fields — a
/// privileged RR session (Admin/CSR/CSR Supervisor) can create a hire
/// request on behalf of any company, same as RR web itself.
class AddMarketVehicleScreen extends ConsumerStatefulWidget {
  const AddMarketVehicleScreen({super.key});

  @override
  ConsumerState<AddMarketVehicleScreen> createState() => _AddMarketVehicleScreenState();
}

class _AddMarketVehicleScreenState extends ConsumerState<AddMarketVehicleScreen> {
  final _hirePersonCompanyCtrl = TextEditingController();
  final _hirePersonUserCtrl = TextEditingController();
  final _ownerCompanyCtrl = TextEditingController();
  final _ownerUserCtrl = TextEditingController();
  final _rcSearchCtrl = TextEditingController();
  final _scrollCtrl = ScrollController();

  String? _hirePersonCompanyId;
  String? _hirePersonUserId;
  String? _ownerCompanyId;
  String? _ownerUserId;
  String? _selectedVehicleId;
  List<Map<String, dynamic>> _ownerVehicles = [];
  bool _loadingVehicles = false;
  DateTime? _startDate;
  DateTime? _endDate;
  bool _submitting = false;

  // Read-only reference lookup — independent of the vehicle actually
  // selected for this hire request above (see _selectedVehicleId).
  // Selecting an RC-search result only fills the field and remembers
  // _historyVehicleId; the actual history fetch only happens once Find is
  // tapped, not on selection.
  String? _historyVehicleId;
  String? _historyVehicleLabel;
  List<Map<String, dynamic>> _historyItems = [];
  bool _loadingHistory = false;
  bool _historySearched = false;
  String? _historyError;

  Future<List<Map<String, dynamic>>> _searchCompanies(String q) =>
      runRrAction(context, ref, () => ref.read(rrSyncApiProvider).searchRrCompanies(q));

  Future<List<Map<String, dynamic>>> _searchUsers(String q) =>
      runRrAction(context, ref, () => ref.read(rrSyncApiProvider).searchRrUsers(q));

  Future<List<Map<String, dynamic>>> _searchVehiclesByRc(String q) =>
      runRrAction(context, ref, () => ref.read(rrSyncApiProvider).searchVehiclesByRc(q));

  Future<void> _findVehicleHistory() async {
    final l10n = AppLocalizations.of(context);
    final vehicleId = _historyVehicleId;
    if (vehicleId == null || vehicleId.isEmpty) {
      _showError(l10n.rrQuickAddHistorySelectFirst);
      return;
    }
    setState(() { _loadingHistory = true; _historyItems = []; _historyError = null; _historySearched = true; });
    try {
      final items = await runRrAction(
          context, ref, () => ref.read(rrSyncApiProvider).getVehicleHireHistory(vehicleId));
      if (!mounted) return;
      setState(() => _historyItems = items);
    } catch (e) {
      if (!mounted) return;
      setState(() => _historyError = l10n.rrQuickAddHistoryFailed);
    } finally {
      if (mounted) setState(() => _loadingHistory = false);
    }
    _scrollToResults();
  }

  /// Nudges the view down just enough to reveal that results appeared below
  /// the Find button — not a full jump to the bottom, just a hint. A single
  /// post-frame callback isn't reliable here: the conditional results
  /// section can still be mid-layout on that exact frame, so
  /// maxScrollExtent reads stale (pre-results) and the "nudge" computes to
  /// nothing. A short settle delay after the frame first renders fixes it.
  void _scrollToResults() {
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      await Future.delayed(const Duration(milliseconds: 100));
      if (!mounted || !_scrollCtrl.hasClients) return;
      final target = (_scrollCtrl.offset + 180).clamp(0.0, _scrollCtrl.position.maxScrollExtent);
      await _scrollCtrl.animateTo(
        target,
        duration: const Duration(milliseconds: 300),
        curve: Curves.easeOut,
      );
    });
  }

  Future<void> _loadOwnerVehicles() async {
    setState(() { _loadingVehicles = true; _ownerVehicles = []; _selectedVehicleId = null; });
    try {
      final vehicles = await runRrAction(context, ref, () => _ownerCompanyId != null
          ? ref.read(rrSyncApiProvider).getCompanyVehicles(_ownerCompanyId!)
          : ref.read(rrSyncApiProvider).getUserVehicles(_ownerUserId!));
      if (!mounted) return;
      setState(() => _ownerVehicles = vehicles);
    } catch (e) {
      if (!mounted) return;
      setState(() => _ownerVehicles = []);
    } finally {
      if (mounted) setState(() => _loadingVehicles = false);
    }
  }

  Future<void> _pickDateTime({required bool isStart}) async {
    final l10n = AppLocalizations.of(context);
    final now = DateTime.now();
    final initial = isStart ? (_startDate ?? now) : (_endDate ?? (_startDate ?? now).add(const Duration(days: 7)));
    // No limits, as RR web's datetime-local inputs (hire-market-vehicle.component.html, test + prod; user 2026-12-01:
    // follow RR fully). Past dates and an end before the start are allowed - gap H8 in
    // md/RR_VEHICLE_OWNERSHIP_AND_HIRE.md section 12.
    final pickedDate = await showDatePicker(
      context: context,
      initialDate: initial,
      firstDate: DateTime(2000),
      lastDate: DateTime(2100),
      helpText: isStart ? l10n.rrQuickAddHiringDateFrom : l10n.rrQuickAddHiringDateTo,
    );
    if (pickedDate == null || !mounted) return;
    final pickedTime = await showTimePicker(
      context: context,
      initialTime: TimeOfDay.fromDateTime(initial),
    );
    if (pickedTime == null) return;
    final combined = DateTime(pickedDate.year, pickedDate.month, pickedDate.day, pickedTime.hour, pickedTime.minute);
    setState(() {
      if (isStart) {
        _startDate = combined;
      } else {
        _endDate = combined;
      }
    });
  }

  Future<void> _submit() async {
    final l10n = AppLocalizations.of(context);
    if (_hirePersonCompanyId == null && _hirePersonUserId == null) {
      _showError(l10n.rrQuickAddSelectHirePerson);
      return;
    }
    if (_ownerCompanyId == null && _ownerUserId == null) {
      _showError(l10n.rrQuickAddSelectVehicleOwner);
      return;
    }
    if (_selectedVehicleId == null) {
      _showError(l10n.rrQuickAddSelectFleetVehicle);
      return;
    }
    final hirePersonId = _hirePersonCompanyId ?? _hirePersonUserId;
    final ownerId = _ownerCompanyId ?? _ownerUserId;
    if (hirePersonId == ownerId) {
      _showError(l10n.rrQuickAddSamePerson);
      return;
    }

    setState(() => _submitting = true);
    try {
      await runRrAction(context, ref, () => ref.read(rrSyncApiProvider).createVehicleHireRequest(
            vehicleId: _selectedVehicleId!,
            ownerCompanyId: _ownerCompanyId,
            ownerUserId: _ownerUserId,
            hirerCompanyId: _hirePersonCompanyId,
            hirerUserId: _hirePersonUserId,
            // RR stores whatever clock digits it's sent as literal UTC (no
            // conversion on its side) — .toUtc() here is required, not
            // cosmetic, or an IST pick lands 5:30h off in RR's DB.
            requestedStartDate: _startDate?.toUtc().toIso8601String(),
            requestedEndDate: _endDate?.toUtc().toIso8601String(),
          ));
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text(l10n.rrQuickAddHireSent, style: _inter(size: 13, color: Colors.white)),
        backgroundColor: _success,
        behavior: SnackBarBehavior.floating,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
      ));
      Navigator.of(context).pop();
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text(l10n.rrQuickAddHireSendFailed, style: _inter(size: 13, color: Colors.white)),
        backgroundColor: _error,
        behavior: SnackBarBehavior.floating,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
      ));
    } finally {
      if (mounted) setState(() => _submitting = false);
    }
  }

  void _showError(String msg) {
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(
      content: Text(msg, style: _inter(size: 13, color: Colors.white)),
      backgroundColor: _error,
      behavior: SnackBarBehavior.floating,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
    ));
  }

  @override
  void dispose() {
    _hirePersonCompanyCtrl.dispose();
    _hirePersonUserCtrl.dispose();
    _ownerCompanyCtrl.dispose();
    _ownerUserCtrl.dispose();
    _rcSearchCtrl.dispose();
    _scrollCtrl.dispose();
    super.dispose();
  }

  String _fmtDateTime(DateTime? d) {
    if (d == null) return AppLocalizations.of(context).rrQuickAddNotSet;
    final dd = d.day.toString().padLeft(2, '0');
    final mm = d.month.toString().padLeft(2, '0');
    final hh = d.hour.toString().padLeft(2, '0');
    final mi = d.minute.toString().padLeft(2, '0');
    return '$dd/$mm/${d.year} $hh:$mi';
  }

  Widget _dualSearchField({
    required String label,
    required TextEditingController companyCtrl,
    required TextEditingController userCtrl,
    required String? companyId,
    required String? userId,
    required void Function(String? companyId, String? userId) onChanged,
    required VoidCallback? onOwnerContextChanged,
  }) {
    final l10n = AppLocalizations.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(label, style: _manrope(size: 13)),
        const SizedBox(height: 6),
        Text(l10n.rrQuickAddSearchByCompany, style: _inter(size: 12)),
        const SizedBox(height: 6),
        RrSearchField<Map<String, dynamic>>(
          label: l10n.rrQuickAddCompanyFirmLabel,
          controller: companyCtrl,
          search: _searchCompanies,
          itemLabel: (c) => c['name'] as String? ?? '',
          onSelected: (c) {
            setState(() {
              onChanged(c['company_id'] as String?, null);
              companyCtrl.text = c['name'] as String? ?? '';
              userCtrl.clear();
            });
            onOwnerContextChanged?.call();
          },
          onCleared: () => setState(() => onChanged(null, userId)),
        ),
        const SizedBox(height: 10),
        Text(l10n.rrQuickAddOrByPhone, style: _inter(size: 12)),
        const SizedBox(height: 6),
        RrSearchField<Map<String, dynamic>>(
          label: l10n.authPhoneNumber,
          hintText: l10n.rrQuickAddPhoneSearchHint,
          controller: userCtrl,
          keyboardType: TextInputType.phone,
          search: _searchUsers,
          itemLabel: (u) => u['name'] as String? ?? '',
          itemSubtitle: (u) => u['phone'] as String? ?? '',
          onSelected: (u) {
            setState(() {
              onChanged(null, u['user_id'] as String?);
              userCtrl.text = '${u['name']} (${u['phone']})';
              companyCtrl.clear();
            });
            onOwnerContextChanged?.call();
          },
          onCleared: () => setState(() => onChanged(companyId, null)),
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return Scaffold(
      appBar: AppBar(title: Text(l10n.rrQuickAddMarketTitle, style: _manrope(size: 17, color: Colors.white)), backgroundColor: _rrBlue),
      body: SingleChildScrollView(
              controller: _scrollCtrl,
              // last button above the phone's navigation bar (user's phone 2026-12-11)
              padding: EdgeInsets.fromLTRB(16, 16, 16, 16 + MediaQuery.viewPaddingOf(context).bottom),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  // ── Vehicle Hire Person ──────────────────────────────────
                  _dualSearchField(
                    label: l10n.rrQuickAddHirePersonLabel,
                    companyCtrl: _hirePersonCompanyCtrl,
                    userCtrl: _hirePersonUserCtrl,
                    companyId: _hirePersonCompanyId,
                    userId: _hirePersonUserId,
                    onChanged: (c, u) { _hirePersonCompanyId = c; _hirePersonUserId = u; },
                    onOwnerContextChanged: null,
                  ),
                  const SizedBox(height: 16),
                  const Divider(),
                  const SizedBox(height: 8),

                  // ── Lender Detail ────────────────────────────────────────
                  Text(l10n.rrQuickAddLenderDetail, style: _manrope(size: 13, color: _rrBlue)),
                  const SizedBox(height: 10),
                  _dualSearchField(
                    label: l10n.rrQuickAddVehicleOwnerLabel,
                    companyCtrl: _ownerCompanyCtrl,
                    userCtrl: _ownerUserCtrl,
                    companyId: _ownerCompanyId,
                    userId: _ownerUserId,
                    onChanged: (c, u) { _ownerCompanyId = c; _ownerUserId = u; },
                    onOwnerContextChanged: _loadOwnerVehicles,
                  ),
                  const SizedBox(height: 14),
                  if (_loadingVehicles)
                    const LinearProgressIndicator()
                  else if (_ownerCompanyId != null || _ownerUserId != null) ...[
                    Text(l10n.rrQuickAddLenderVehicles, style: _inter(size: 12, weight: FontWeight.w600)),
                    const SizedBox(height: 6),
                    _ownerVehicles.isEmpty
                        ? Text(l10n.rrQuickAddNoOwnerVehicles, style: _inter(size: 12, color: _secondary))
                        : DropdownButtonFormField<String>(
                            value: _selectedVehicleId,
                            isExpanded: true,
                            decoration: InputDecoration(
                              border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
                              hintText: l10n.rrQuickAddSelectVehicleHint,
                            ),
                            items: _ownerVehicles.map((v) {
                              final model = v['model_name'] as String? ?? '';
                              final number = v['number'] as String? ?? '';
                              final label = [
                                if (model.isNotEmpty) model,
                                if (number.isNotEmpty) '($number)',
                              ].join(' ');
                              return DropdownMenuItem(
                                value: v['rr_vehicle_id'] as String,
                                child: Text(label.isEmpty ? l10n.rrQuickAddUnknown : label, overflow: TextOverflow.ellipsis),
                              );
                            }).toList(),
                            onChanged: (v) => setState(() => _selectedVehicleId = v),
                          ),
                  ],
                  const SizedBox(height: 20),

                  // ── Hiring Request Date ─────────────────────────────────
                  Text(l10n.rrQuickAddHiringRequestDate, style: _manrope(size: 13, color: _rrBlue)),
                  const SizedBox(height: 8),
                  // one under the other: side by side, a date + time wrapped (phone 2026-12-12)
                  SizedBox(
                    width: double.infinity,
                    child: OutlinedButton(
                      onPressed: () => _pickDateTime(isStart: true),
                      child: Text(l10n.rrQuickAddFromLine(_fmtDateTime(_startDate)), style: _inter(size: 13)),
                    ),
                  ),
                  const SizedBox(height: 10),
                  SizedBox(
                    width: double.infinity,
                    child: OutlinedButton(
                      onPressed: () => _pickDateTime(isStart: false),
                      child: Text(l10n.rrQuickAddToLine(_fmtDateTime(_endDate)), style: _inter(size: 13)),
                    ),
                  ),
                  const SizedBox(height: 28),
                  SizedBox(
                    width: double.infinity,
                    child: ElevatedButton(
                      onPressed: _submitting ? null : _submit,
                      style: ElevatedButton.styleFrom(
                        backgroundColor: _accent,
                        padding: const EdgeInsets.symmetric(vertical: 14),
                        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
                      ),
                      child: _submitting
                          ? const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(color: Colors.white, strokeWidth: 2))
                          : Text(l10n.commonSubmit, style: _manrope(size: 14, color: Colors.white)),
                    ),
                  ),
                  const SizedBox(height: 28),
                  const Divider(),
                  const SizedBox(height: 8),

                  // ── Vehicle history lookup (read-only reference) ──────────
                  // Independent of the form above — search any vehicle by RC
                  // number, then tap Find to see its full hire history.
                  // Selecting a search result only fills the field; it does
                  // not affect vehicle selection for the actual request
                  // above (Lender Detail → Lender Vehicles).
                  Container(
                    padding: const EdgeInsets.all(14),
                    decoration: BoxDecoration(
                      color: const Color(0xFFF7F8FA),
                      border: Border.all(color: _border),
                      borderRadius: BorderRadius.circular(12),
                    ),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Row(
                          children: [
                            const Icon(Icons.history_rounded, size: 18, color: _secondary),
                            const SizedBox(width: 6),
                            Text(l10n.rrQuickAddCheckHistory, style: _manrope(size: 13)),
                          ],
                        ),
                        const SizedBox(height: 2),
                        Text(l10n.rrQuickAddHistoryHint,
                            style: _inter(size: 11.5)),
                        const SizedBox(height: 10),
                        RrSearchField<Map<String, dynamic>>(
                          label: l10n.stageS1RcNumber,
                          hintText: l10n.rrQuickAddRcHint,
                          controller: _rcSearchCtrl,
                          inputFormatters: rcNumberInputFormatters,
                          search: _searchVehiclesByRc,
                          itemLabel: (v) => v['rc_number'] as String? ?? '',
                          itemSubtitle: (v) => v['owner_name'] as String? ?? '',
                          onSelected: (v) {
                            final rc = v['rc_number'] as String? ?? '';
                            final owner = v['owner_name'] as String? ?? '';
                            setState(() {
                              _rcSearchCtrl.text = owner.isEmpty ? rc : '$rc | $owner';
                              _historyVehicleId = v['vehicle_id'] as String?;
                              _historyVehicleLabel = rc;
                              // Selecting a new vehicle invalidates whatever
                              // was previously found — require Find again.
                              _historyItems = [];
                              _historyError = null;
                              _historySearched = false;
                            });
                          },
                          onCleared: () => setState(() {
                            _historyVehicleId = null;
                            _historyVehicleLabel = null;
                            _historyItems = [];
                            _historyError = null;
                            _historySearched = false;
                          }),
                        ),
                        const SizedBox(height: 10),
                        SizedBox(
                          width: double.infinity,
                          child: OutlinedButton(
                            onPressed: (_historyVehicleId == null || _loadingHistory) ? null : _findVehicleHistory,
                            child: _loadingHistory
                                ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                                : Text(l10n.rrQuickAddFind, style: _manrope(size: 13, color: _rrBlue)),
                          ),
                        ),
                        if (_historyError != null) ...[
                          const SizedBox(height: 10),
                          Text(_historyError!, style: _inter(size: 12, color: _error)),
                        ] else if (_historySearched && !_loadingHistory) ...[
                          const SizedBox(height: 10),
                          if (_historyItems.isEmpty)
                            Text(l10n.rrQuickAddNoHistory('$_historyVehicleLabel'),
                                style: _inter(size: 12))
                          else
                            ...(_historyItems.map((item) => Container(
                                  margin: const EdgeInsets.only(bottom: 8),
                                  padding: const EdgeInsets.all(10),
                                  decoration: BoxDecoration(
                                    color: Colors.white,
                                    border: Border.all(color: _border),
                                    borderRadius: BorderRadius.circular(10),
                                  ),
                                  child: Column(
                                    crossAxisAlignment: CrossAxisAlignment.start,
                                    children: [
                                      Row(
                                        children: [
                                          Expanded(
                                            child: Text(
                                              item['model'] as String? ?? '',
                                              style: _inter(size: 12, weight: FontWeight.w600, color: _onSurface),
                                            ),
                                          ),
                                          Container(
                                            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                                            decoration: BoxDecoration(
                                              color: _historyStatusColor(item['status'] as String? ?? '')
                                                  .withValues(alpha: 0.1),
                                              borderRadius: BorderRadius.circular(20),
                                            ),
                                            child: Text(
                                              _historyStatusLabel(l10n, item['status'] as String? ?? ''),
                                              style: _inter(size: 10.5, weight: FontWeight.w700,
                                                  color: _historyStatusColor(item['status'] as String? ?? '')),
                                            ),
                                          ),
                                        ],
                                      ),
                                      const SizedBox(height: 4),
                                      Text(
                                        l10n.rrQuickAddOwnerLine(
                                            '${item['owner_name'] ?? '—'}'
                                            '${(item['owner_phone'] as String?)?.isNotEmpty == true ? ' (${item['owner_phone']})' : ''}'),
                                        style: _inter(size: 11.5),
                                      ),
                                      Text(
                                        l10n.rrQuickAddContractorLine(
                                            '${item['contractor_name'] ?? '—'}'
                                            '${(item['contractor_phone'] as String?)?.isNotEmpty == true ? ' (${item['contractor_phone']})' : ''}'
                                            '${(item['contractor_business_type'] as String?)?.isNotEmpty == true ? ' (${item['contractor_business_type']})' : ''}'),
                                        style: _inter(size: 11.5),
                                      ),
                                      if (item['requested_start_date'] != null) ...[
                                        const SizedBox(height: 2),
                                        Text(
                                          l10n.rrQuickAddRequestedRangeTo(_fmtHistoryDateTime(item['requested_start_date']), _fmtHistoryDateTime(item['requested_end_date'])),
                                          style: _inter(size: 11),
                                        ),
                                      ],
                                      if (item['approved_start_date'] != null) ...[
                                        Text(
                                          l10n.rrQuickAddApprovedRange(_fmtHistoryDateTime(item['approved_start_date']), _fmtHistoryDateTime(item['approved_end_date'])),
                                          style: _inter(size: 11),
                                        ),
                                      ],
                                      if (item['termination_date'] != null) ...[
                                        Text(
                                          l10n.rrQuickAddTerminatedLine(_fmtHistoryDateTime(item['termination_date'])),
                                          style: _inter(size: 11),
                                        ),
                                      ],
                                    ],
                                  ),
                                ))),
                        ],
                      ],
                    ),
                  ),
                ],
              ),
            ),
    );
  }
}
