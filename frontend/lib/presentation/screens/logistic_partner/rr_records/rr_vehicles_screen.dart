import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'package:fleet_management/l10n/app_localizations.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/rr_quick_add/add_rr_vehicle_screen.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/rr_records/rr_records_ui.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/rr_records/rr_vehicle_details_screen.dart';
import 'package:fleet_management/presentation/widgets/rr_login_dialog.dart';
import 'package:fleet_management/presentation/widgets/rr_search_field.dart';
import 'package:fleet_management/providers/auth_provider.dart';
import 'package:fleet_management/providers/rr_sync_provider.dart';

/// A picked filter value: RR id + the name shown on its chip.
class RrPick {
  final String id;
  final String name;
  const RrPick(this.id, this.name);
}

/// RR web's Vehicles "Find" (md/RR_WEB_SCREENS_ALL_OPTIONS.md 1.1), plus the owner person. Kept while paging (RR web drops it).
class RrVehicleFilters {
  final RrPick? state;
  final RrPick? city;
  final RrPick? company;
  final RrPick? owner;
  final String? verification;              // RR's own values: Verified / Not Verified / Pending
  const RrVehicleFilters({this.state, this.city, this.company, this.owner, this.verification});

  static const verifications = ['Verified', 'Not Verified', 'Pending'];

  int get count => [state, city, company, owner, verification].where((v) => v != null).length;

  RrVehicleFilters without(String key) => RrVehicleFilters(
        state: key == 'state' ? null : state,
        city: key == 'city' ? null : city,
        company: key == 'company' ? null : company,
        owner: key == 'owner' ? null : owner,
        verification: key == 'verification' ? null : verification,
      );
}

/// Vehicles (RR records): RR web's Vehicles list on one screen, like RR web (user 2026-12-10): newest first; Find = any part
/// of the RC + RR web's Find filters (sheet, removable chips); Add vehicle at the top; every row has a menu with Edit, Clone
/// and Delete (RR web's toolbar actions). A row tap = Edit.
class RrVehiclesScreen extends ConsumerStatefulWidget {
  const RrVehiclesScreen({super.key});

  @override
  ConsumerState<RrVehiclesScreen> createState() => _RrVehiclesScreenState();
}

class _RrVehiclesScreenState extends ConsumerState<RrVehiclesScreen> {
  static const _perPage = 20;
  final _rcCtrl = TextEditingController();
  Timer? _debounce;
  int _seq = 0;
  RrVehicleFilters _filters = const RrVehicleFilters();
  final List<Map<String, dynamic>> _items = [];
  int _page = 0;
  int? _total;
  bool _hasMore = false;
  bool _loading = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _reload());
  }

  @override
  void dispose() {
    _debounce?.cancel();
    _rcCtrl.dispose();
    super.dispose();
  }

  String get _rc => _rcCtrl.text.trim();

  Future<void> _reload() => _fetch(reset: true);

  Future<void> _fetch({required bool reset}) async {
    if (_rc.length == 1) {                        // RR needs 2 characters; wait for the next one
      setState(() { _seq++; _items.clear(); _total = null; _hasMore = false; _loading = false; _error = null; });
      return;
    }
    final seq = ++_seq;
    final page = reset ? 1 : _page + 1;
    setState(() { _loading = true; _error = null; if (reset) { _items.clear(); _total = null; _hasMore = false; } });
    try {
      final f = _filters;
      final body = await runRrAction(context, ref, () => ref.read(rrSyncApiProvider).listRrVehicles(
            rc: _rc, stateId: f.state?.id, cityId: f.city?.id, companyId: f.company?.id, ownerUserId: f.owner?.id,
            verification: f.verification, page: page, perPage: _perPage));
      if (!mounted || seq != _seq) return;
      setState(() {
        _items.addAll((body['items'] as List? ?? []).cast<Map<String, dynamic>>());
        _page = page;
        _total = body['total'] as int?;
        _hasMore = body['has_more'] == true;
      });
    } catch (e) {
      if (!mounted || seq != _seq) return;
      setState(() => _error = ref.read(apiServiceProvider).handleError(e));
    } finally {
      if (mounted && seq == _seq) setState(() => _loading = false);
    }
  }

  void _onRcChanged(String _) {
    _debounce?.cancel();
    _debounce = Timer(const Duration(milliseconds: 400), _reload);
    setState(() {});
  }

  void _setFilters(RrVehicleFilters f) {
    setState(() => _filters = f);
    _reload();
  }

  Future<void> _openFilters() async {
    final picked = await showModalBottomSheet<RrVehicleFilters>(
      context: context,
      isScrollControlled: true,
      showDragHandle: true,
      backgroundColor: Colors.white,
      builder: (_) => _VehicleFilterSheet(initial: _filters, ref: ref),
    );
    if (picked != null) _setFilters(picked);
  }

  Future<void> _add() async {
    final created = await Navigator.of(context).push<Object?>(MaterialPageRoute(
        builder: (_) => AddRrVehicleScreen(initialRc: _rc.replaceAll(RegExp(r'\s'), ''))));
    if (created != null && mounted) _reload();
  }

  Future<void> _edit(Map<String, dynamic> v) async {
    await Navigator.of(context).push<Object?>(MaterialPageRoute(
        builder: (_) => RrVehicleDetailsScreen(vehicleId: v['vehicle_id'] as String, rcNumber: v['rc_number'] as String? ?? '')));
    if (mounted) _reload();                          // show what was changed
  }

  /// RR web's Clone: the Add form filled from this truck (model, body, travel places); RC and owner left for the new truck.
  Future<void> _clone(Map<String, dynamic> v) async {
    final Map<String, dynamic> full;
    try {
      full = await runRrAction(context, ref, () => ref.read(rrSyncApiProvider).getRrVehicle(v['vehicle_id'] as String));
    } catch (e) {
      if (mounted) _say(ref.read(apiServiceProvider).handleError(e), error: true);
      return;
    }
    if (!mounted) return;
    final created = await Navigator.of(context).push<Object?>(MaterialPageRoute(builder: (_) => AddRrVehicleScreen(cloneFrom: full)));
    if (created != null && mounted) _reload();
  }

  /// RR web's Delete: "Are you sure?" -> DELETE vehicles/{id}. RR refuses every vehicle delete; its answer is shown.
  Future<void> _delete(Map<String, dynamic> v) async {
    final l10n = AppLocalizations.of(context);
    final rc = RcPlate.grouped(v['rc_number'] as String? ?? '');
    final sure = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(l10n.bookingAreYouSure),
        content: Text(l10n.rrVehicleDeleteQuestion(rc)),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: Text(l10n.commonCancel)),
          TextButton(onPressed: () => Navigator.pop(ctx, true),
              child: Text(l10n.commonDelete, style: const TextStyle(color: RrTone.error))),
        ],
      ),
    );
    if (sure != true || !mounted) return;
    try {
      await runRrAction(context, ref, () => ref.read(rrSyncApiProvider).deleteRrVehicle(v['vehicle_id'] as String));
      if (mounted) _reload();
    } catch (e) {
      if (mounted) _say(ref.read(apiServiceProvider).handleError(e), error: true);
    }
  }

  void _say(String text, {bool error = false}) => ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text(text),
        backgroundColor: error ? RrTone.error : null,
        behavior: SnackBarBehavior.floating,
      ));

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return Scaffold(
      backgroundColor: Colors.white,
      appBar: AppBar(
        title: Text(l10n.rrRecordsVehicles, style: RrTone.title(size: 17, color: Colors.white)),
        backgroundColor: RrTone.blue,
        foregroundColor: Colors.white,
      ),
      body: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          _searchBar(l10n),
          if (_loading) const LinearProgressIndicator(minHeight: 2, color: RrTone.blue, backgroundColor: RrTone.paper),
          Expanded(child: RefreshIndicator(onRefresh: _reload, child: _list(l10n))),
        ],
      ),
    );
  }

  Widget _searchBar(AppLocalizations l10n) {
    final f = _filters;
    final chips = <Widget>[
      if (f.state != null) _chip(l10n.rrVehiclesFilterState, f.state!.name, 'state'),
      if (f.city != null) _chip(l10n.rrVehiclesFilterCity, f.city!.name, 'city'),
      if (f.company != null) _chip(l10n.rrVehiclesFilterCompany, f.company!.name, 'company'),
      if (f.owner != null) _chip(l10n.rrVehiclesFilterOwner, f.owner!.name, 'owner'),
      if (f.verification != null) _chip(l10n.rrVehiclesFilterVerification, f.verification!, 'verification'),
    ];
    return Container(
      color: RrTone.paper,
      padding: const EdgeInsets.fromLTRB(16, 12, 8, 10),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          Expanded(
            child: TextField(
              controller: _rcCtrl,
              textCapitalization: TextCapitalization.characters,
              inputFormatters: [FilteringTextInputFormatter.allow(RegExp(r'[A-Za-z0-9 \-]')), LengthLimitingTextInputFormatter(14)],
              textInputAction: TextInputAction.search,
              onChanged: _onRcChanged,
              onSubmitted: (_) { _debounce?.cancel(); _reload(); },
              style: RrTone.body(size: 15, color: RrTone.ink),
              decoration: rrSearchDecoration(
                hint: l10n.rrRecordsVehicleHint,
                onClear: _rcCtrl.text.isEmpty ? null : () { _rcCtrl.clear(); _onRcChanged(''); },
                clearTooltip: l10n.commonClose,
              ),
            ),
          ),
          const SizedBox(width: 4),
          Badge(
            isLabelVisible: f.count > 0,
            label: Text('${f.count}'),
            backgroundColor: RrTone.orange,
            child: IconButton(
              tooltip: l10n.rrVehiclesFilters,
              onPressed: _openFilters,
              icon: const Icon(Icons.tune, color: RrTone.blue),
            ),
          ),
        ]),
        if (chips.isNotEmpty) ...[
          const SizedBox(height: 8),
          Wrap(spacing: 6, runSpacing: 6, children: chips),
        ],
        const SizedBox(height: 8),
        Align(
          alignment: Alignment.centerRight,
          child: Padding(
            padding: const EdgeInsets.only(right: 8),
            child: FilledButton.icon(
              onPressed: _add,
              style: FilledButton.styleFrom(backgroundColor: RrTone.orange, visualDensity: VisualDensity.compact),
              icon: const Icon(Icons.add, size: 18),
              label: Text(l10n.lpDashAddVehicle, style: RrTone.title(size: 13.5, color: Colors.white)),
            ),
          ),
        ),
      ]),
    );
  }

  Widget _chip(String label, String value, String key) => InputChip(
        label: Text('$label: $value', style: RrTone.body(size: 12.5, color: RrTone.ink)),
        onDeleted: () => _setFilters(_filters.without(key)),
        backgroundColor: Colors.white,
        side: const BorderSide(color: RrTone.hairline),
        visualDensity: VisualDensity.compact,
      );

  Widget _list(AppLocalizations l10n) {
    Widget message(String text, {List<Widget> actions = const []}) => ListView(
          padding: const EdgeInsets.fromLTRB(24, 32, 24, 0),
          children: [Text(text, style: RrTone.body(size: 14)), const SizedBox(height: 12), Wrap(spacing: 8, children: actions)],
        );
    if (_error != null && _items.isEmpty) {
      return message(l10n.rrRecordsSearchFailed(_error!), actions: [TextButton(onPressed: _reload, child: Text(l10n.commonRetry))]);
    }
    if (_rc.length == 1) return message(l10n.rrRecordsTypeMore(2));
    if (_items.isEmpty) {
      if (_loading) return const SizedBox.shrink();
      return message(l10n.rrVehiclesNoneMatch, actions: [
        if (_filters.count > 0) TextButton(onPressed: () => _setFilters(const RrVehicleFilters()), child: Text(l10n.rrVehiclesClearFilters)),
        OutlinedButton.icon(
          onPressed: _add,
          icon: const Icon(Icons.local_shipping_outlined, color: RrTone.orange),
          label: Text(l10n.lpDashAddVehicle, style: RrTone.title(size: 14, color: RrTone.orange)),
          style: OutlinedButton.styleFrom(side: const BorderSide(color: RrTone.orange)),
        ),
      ]);
    }
    return ListView.separated(
      padding: const EdgeInsets.only(bottom: 24),
      itemCount: _items.length + 2,
      separatorBuilder: (_, i) => i == 0 || i >= _items.length
          ? const SizedBox.shrink()
          : const Divider(height: 1, thickness: 1, indent: 16, color: RrTone.hairline),
      itemBuilder: (context, i) {
        if (i == 0) {
          return Padding(
            padding: const EdgeInsets.fromLTRB(16, 10, 16, 2),
            child: Text(_total == null ? '' : l10n.rrVehiclesCount(_total!), style: RrTone.body(size: 12)),
          );
        }
        if (i == _items.length + 1) return _loadMore(l10n);
        return _row(_items[i - 1], l10n);
      },
    );
  }

  Widget _row(Map<String, dynamic> v, AppLocalizations l10n) {
    final owner = (v['owner'] as Map?)?['name'] as String? ?? '';
    final company = (v['company'] as Map?)?['name'] as String? ?? '';
    final who = [owner, if (company.isNotEmpty) '($company)'].where((s) => s.isNotEmpty).join(' ');
    final places = (v['travel_places'] as List? ?? []).join(', ');
    final model = (v['model'] as String? ?? '').trim();
    return InkWell(
      onTap: () => _edit(v),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 14, 0, 14),
        child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          RcPlate(v['rc_number'] as String? ?? ''),
          const SizedBox(width: 14),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Row(children: [
                Expanded(child: Text(model.isEmpty ? '—' : model, style: RrTone.title(size: 14.5), maxLines: 1, overflow: TextOverflow.ellipsis)),
                const SizedBox(width: 8),
                RrVerificationText(v['verification'] as String? ?? ''),
              ]),
              if (who.isNotEmpty) ...[
                const SizedBox(height: 3),
                Text(l10n.rrRecordsOwner(who), style: RrTone.body(size: 12.5), maxLines: 1, overflow: TextOverflow.ellipsis),
              ],
              if (places.isNotEmpty) ...[
                const SizedBox(height: 2),
                Text(places, style: RrTone.body(size: 12), maxLines: 1, overflow: TextOverflow.ellipsis),
              ],
            ]),
          ),
          PopupMenuButton<String>(
            icon: const Icon(Icons.more_vert, color: RrTone.slate),
            onSelected: (a) => switch (a) { 'edit' => _edit(v), 'clone' => _clone(v), _ => _delete(v) },
            itemBuilder: (_) => [
              PopupMenuItem(value: 'edit', child: Text(l10n.commonEdit)),
              PopupMenuItem(value: 'clone', child: Text(l10n.rrRecordsClone)),
              PopupMenuItem(value: 'delete', child: Text(l10n.commonDelete, style: const TextStyle(color: RrTone.error))),
            ],
          ),
        ]),
      ),
    );
  }

  Widget _loadMore(AppLocalizations l10n) {
    if (_error != null) {
      return Padding(
        padding: const EdgeInsets.all(16),
        child: Row(children: [
          Expanded(child: Text(l10n.rrRecordsSearchFailed(_error!), style: RrTone.body(size: 12.5, color: RrTone.error))),
          TextButton(onPressed: () => _fetch(reset: false), child: Text(l10n.commonRetry)),
        ]),
      );
    }
    if (!_hasMore) return const SizedBox(height: 8);
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 12, 16, 0),
      child: Center(
        child: TextButton(
          onPressed: _loading ? null : () => _fetch(reset: false),
          child: Text(_total == null ? l10n.rrVehiclesLoadMoreNoTotal : l10n.rrVehiclesLoadMore(_items.length, _total!)),
        ),
      ),
    );
  }
}

/// The filter sheet: RR web's Find fields (travel state, travel city, owner company, verification) and the owner person.
class _VehicleFilterSheet extends StatefulWidget {
  final RrVehicleFilters initial;
  final WidgetRef ref;
  const _VehicleFilterSheet({required this.initial, required this.ref});

  @override
  State<_VehicleFilterSheet> createState() => _VehicleFilterSheetState();
}

class _VehicleFilterSheetState extends State<_VehicleFilterSheet> {
  late RrPick? _state = widget.initial.state;
  late RrPick? _city = widget.initial.city;
  late RrPick? _company = widget.initial.company;
  late RrPick? _owner = widget.initial.owner;
  late String? _verification = widget.initial.verification;
  late final _stateCtrl = TextEditingController(text: _state?.name ?? '');
  late final _cityCtrl = TextEditingController(text: _city?.name ?? '');
  late final _companyCtrl = TextEditingController(text: _company?.name ?? '');
  late final _ownerCtrl = TextEditingController(text: _owner?.name ?? '');

  @override
  void dispose() {
    for (final c in [_stateCtrl, _cityCtrl, _companyCtrl, _ownerCtrl]) {
      c.dispose();
    }
    super.dispose();
  }

  Future<List<Map<String, dynamic>>> _rr(Future<List<Map<String, dynamic>>> Function() call) =>
      runRrAction(context, widget.ref, call);

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final api = widget.ref.read(rrSyncApiProvider);
    return Padding(
      padding: EdgeInsets.only(bottom: MediaQuery.of(context).viewInsets.bottom),
      child: SingleChildScrollView(
        padding: EdgeInsets.fromLTRB(20, 0, 20, 20 + MediaQuery.viewPaddingOf(context).bottom),   // buttons above the navigation bar (phone 2026-12-12)
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
          Text(l10n.rrVehiclesFilters, style: RrTone.title(size: 18)),
          const SizedBox(height: 16),
          RrSearchField<Map<String, dynamic>>(
            label: l10n.rrVehiclesFilterState,
            controller: _stateCtrl,
            search: (q) => api.searchRrStates(q),
            itemLabel: (s) => s['name'] as String? ?? '',
            onSelected: (s) => setState(() { _state = RrPick(s['rr_state_id'] as String, s['name'] as String? ?? ''); _stateCtrl.text = _state!.name; }),
            onCleared: () => _state = null,
          ),
          const SizedBox(height: 12),
          RrSearchField<Map<String, dynamic>>(
            label: l10n.rrVehiclesFilterCity,
            controller: _cityCtrl,
            search: (q) => api.searchRrCities(q),
            itemLabel: (c) => c['name'] as String? ?? '',
            onSelected: (c) => setState(() { _city = RrPick(c['rr_city_id'] as String, c['name'] as String? ?? ''); _cityCtrl.text = _city!.name; }),
            onCleared: () => _city = null,
          ),
          const SizedBox(height: 12),
          RrSearchField<Map<String, dynamic>>(
            label: l10n.rrVehiclesFilterCompany,
            controller: _companyCtrl,
            search: (q) => _rr(() => api.searchRrCompanies(q)),
            itemLabel: (c) => c['name'] as String? ?? '',
            onSelected: (c) => setState(() { _company = RrPick(c['company_id'] as String, c['name'] as String? ?? ''); _companyCtrl.text = _company!.name; }),
            onCleared: () => _company = null,
          ),
          const SizedBox(height: 12),
          RrSearchField<Map<String, dynamic>>(
            label: l10n.rrVehiclesFilterOwner,
            hintText: l10n.rrRecordsDriverHint,
            controller: _ownerCtrl,
            search: (q) => _rr(() => api.searchRrUsers(q)),
            itemLabel: (u) => u['name'] as String? ?? '',
            itemSubtitle: (u) => '${u['phone'] ?? ''}',
            onSelected: (u) => setState(() { _owner = RrPick(u['user_id'] as String, u['name'] as String? ?? ''); _ownerCtrl.text = _owner!.name; }),
            onCleared: () => _owner = null,
          ),
          const SizedBox(height: 16),
          Text(l10n.rrVehiclesFilterVerification, style: RrTone.body(size: 13, weight: FontWeight.w600, color: RrTone.ink)),
          const SizedBox(height: 8),
          Wrap(spacing: 8, runSpacing: 8, children: [
            ChoiceChip(label: Text(l10n.rrVehiclesAny), selected: _verification == null, onSelected: (_) => setState(() => _verification = null)),
            for (final v in RrVehicleFilters.verifications)
              ChoiceChip(label: Text(v), selected: _verification == v, onSelected: (_) => setState(() => _verification = v)),
          ]),
          const SizedBox(height: 24),
          Row(children: [
            Expanded(
              child: TextButton(
                onPressed: () => Navigator.pop(context, const RrVehicleFilters()),
                child: Text(l10n.rrVehiclesClearFilters, textAlign: TextAlign.center),
              ),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: FilledButton(
              style: FilledButton.styleFrom(backgroundColor: RrTone.orange, padding: const EdgeInsets.symmetric(horizontal: 22, vertical: 14)),
              onPressed: () => Navigator.pop(context, RrVehicleFilters(
                  state: _stateCtrl.text.trim().isEmpty ? null : _state,
                  city: _cityCtrl.text.trim().isEmpty ? null : _city,
                  company: _companyCtrl.text.trim().isEmpty ? null : _company,
                  owner: _ownerCtrl.text.trim().isEmpty ? null : _owner,
                  verification: _verification)),
                child: Text(l10n.rrVehiclesShow, textAlign: TextAlign.center, style: RrTone.title(size: 14, color: Colors.white)),
              ),
            ),
          ]),
        ]),
      ),
    );
  }
}
