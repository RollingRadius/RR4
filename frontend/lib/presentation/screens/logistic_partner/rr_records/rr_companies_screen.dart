import 'dart:async';
import 'dart:io' show HttpDate;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'package:fleet_management/l10n/app_localizations.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/rr_quick_add/add_rr_company_screen.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/rr_records/rr_company_edit_screen.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/rr_records/rr_records_ui.dart';
import 'package:fleet_management/presentation/widgets/rr_login_dialog.dart';
import 'package:fleet_management/providers/auth_provider.dart';
import 'package:fleet_management/providers/rr_sync_provider.dart';

/// RR's dates come as "Wed, 09 Dec 2026 13:18:18 GMT" (Eve) or ISO; shown in local time like RR web's "Created At".
String rrDateTime(dynamic value) {
  if (value == null) return '';
  final text = '$value';
  DateTime? d = DateTime.tryParse(text);
  if (d == null) {
    try {
      d = HttpDate.parse(text);
    } catch (_) {
      return text;
    }
  }
  d = d.toLocal();
  String two(int n) => n.toString().padLeft(2, '0');
  final h = d.hour % 12 == 0 ? 12 : d.hour % 12;
  return '${two(d.day)}/${two(d.month)}/${d.year}, $h:${two(d.minute)} ${d.hour < 12 ? 'AM' : 'PM'}';
}

/// Companies (RR records): RR web's Companies list on this one screen, like RR web (user 2026-12-10): the newest companies
/// show under the search bar as soon as it opens (RR's get_all_companies, 10 a page); typing narrows the same list (start of
/// the name / business type / company function, or part of the owner's phone - RR's own search). Add Company at the top;
/// every row has a menu with Clone and Delete (RR web's soft delete; RR allows it for a CSR or the primary owner).
class RrCompaniesScreen extends ConsumerStatefulWidget {
  const RrCompaniesScreen({super.key});

  @override
  ConsumerState<RrCompaniesScreen> createState() => _RrCompaniesScreenState();
}

class _RrCompaniesScreenState extends ConsumerState<RrCompaniesScreen> {
  static const _perPage = 10; // RR web's page size
  final _qCtrl = TextEditingController();
  Timer? _debounce;
  int _seq = 0;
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
    _qCtrl.dispose();
    super.dispose();
  }

  String get _q => _qCtrl.text.trim();

  Future<void> _reload() => _fetch(reset: true);

  Future<void> _fetch({required bool reset}) async {
    final seq = ++_seq;
    final page = reset ? 1 : _page + 1;
    setState(() {
      _loading = true;
      _error = null;
      if (reset) {
        _items.clear();
        _total = null;
        _hasMore = false;
      }
    });
    try {
      final body = await runRrAction(
          context, ref, () => ref.read(rrSyncApiProvider).listRrCompanies(q: _q, page: page, perPage: _perPage));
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

  void _onChanged(String _) {
    _debounce?.cancel();
    _debounce = Timer(const Duration(milliseconds: 400), _reload);
    setState(() {});
  }

  Future<void> _add() async {
    final created =
        await Navigator.of(context).push<Object?>(MaterialPageRoute(builder: (_) => AddRrCompanyScreen(initialName: _q)));
    if (created != null && mounted) _reload();
  }

  /// RR web's Edit: the Edit company page (every card); the list shows the changes when it comes back.
  Future<void> _edit(Map<String, dynamic> c) async {
    await Navigator.of(context)
        .push<void>(MaterialPageRoute(builder: (_) => RrCompanyEditScreen(companyId: c['company_id'] as String)));
    if (mounted) _reload();
  }

  /// RR web's Clone: the Add form filled from this company; saved as a new company with a new name.
  Future<void> _clone(Map<String, dynamic> c) async {
    final created =
        await Navigator.of(context).push<Object?>(MaterialPageRoute(builder: (_) => AddRrCompanyScreen(cloneFrom: c)));
    if (created != null && mounted) _reload();
  }

  /// RR web's Delete: "Are you sure?" -> DELETE companies/{id} with the row's _etag. RR soft-deletes it.
  Future<void> _delete(Map<String, dynamic> c) async {
    final l10n = AppLocalizations.of(context);
    final sure = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(l10n.bookingAreYouSure),
        content: Text(l10n.rrCompanyDeleteQuestion(c['name'] as String? ?? '')),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: Text(l10n.commonCancel)),
          TextButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: Text(l10n.commonDelete, style: const TextStyle(color: RrTone.error))),
        ],
      ),
    );
    if (sure != true || !mounted) return;
    try {
      await runRrAction(
          context, ref, () => ref.read(rrSyncApiProvider).deleteRrCompany(c['company_id'] as String, c['etag'] as String? ?? ''));
      if (!mounted) return;
      _say(l10n.rrCompanyDeleted);
      _reload();
    } catch (e) {
      if (mounted) _say(ref.read(apiServiceProvider).handleError(e), error: true);
    }
  }

  void _say(String text, {bool error = false}) => ScaffoldMessenger.of(context)
    ..hideCurrentSnackBar() // the newest answer replaces the last one
    ..showSnackBar(SnackBar(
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
        title: Text(l10n.rrRecordsCompanies, style: RrTone.title(size: 17, color: Colors.white)),
        backgroundColor: RrTone.blue,
        foregroundColor: Colors.white,
      ),
      floatingActionButton: FloatingActionButton.extended(
        // bottom right (user 2026-12-10)
        onPressed: _add,
        backgroundColor: RrTone.orange,
        foregroundColor: Colors.white,
        icon: const Icon(Icons.apartment_outlined, size: 20), // user's pick 2026-12-10: building icon + text
        label: Text(l10n.lpDashAddCompany, style: RrTone.title(size: 13.5, color: Colors.white)),
        extendedPadding: const EdgeInsets.symmetric(horizontal: 16),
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

  Widget _searchBar(AppLocalizations l10n) => Container(
        color: RrTone.paper,
        padding: const EdgeInsets.fromLTRB(16, 12, 16, 10),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          TextField(
            controller: _qCtrl,
            textCapitalization: TextCapitalization.words,
            textInputAction: TextInputAction.search,
            onChanged: _onChanged,
            onSubmitted: (_) {
              _debounce?.cancel();
              _reload();
            },
            style: RrTone.body(size: 15, color: RrTone.ink),
            decoration: rrSearchDecoration(
              hint: l10n.rrCompaniesHint,
              onClear: _qCtrl.text.isEmpty
                  ? null
                  : () {
                      _qCtrl.clear();
                      _onChanged('');
                    },
              clearTooltip: l10n.commonClose,
            ),
          ),
        ]),
      );

  Widget _list(AppLocalizations l10n) {
    Widget message(String text) => ListView(
          padding: const EdgeInsets.fromLTRB(24, 32, 24, 0),
          children: [Text(text, style: RrTone.body(size: 14))],
        );
    if (_error != null && _items.isEmpty) {
      return ListView(padding: const EdgeInsets.fromLTRB(24, 32, 24, 0), children: [
        Text(l10n.rrRecordsSearchFailed(_error!), style: RrTone.body(size: 14)),
        const SizedBox(height: 12),
        Align(alignment: Alignment.centerLeft, child: TextButton(onPressed: _reload, child: Text(l10n.commonRetry))),
      ]);
    }
    if (_items.isEmpty) return _loading ? const SizedBox.shrink() : message(l10n.rrCompaniesNoneMatch);
    return ListView.separated(
      padding: const EdgeInsets.only(bottom: 96), // room for the Add Company button
      itemCount: _items.length + 2,
      separatorBuilder: (_, i) => i == 0 || i >= _items.length
          ? const SizedBox.shrink()
          : const Divider(height: 1, thickness: 1, indent: 16, color: RrTone.hairline),
      itemBuilder: (context, i) {
        if (i == 0) {
          return Padding(
            padding: const EdgeInsets.fromLTRB(16, 10, 16, 2),
            child: Text(_total == null ? '' : l10n.rrCompaniesCount(_total!), style: RrTone.body(size: 12)),
          );
        }
        if (i == _items.length + 1) return _loadMore(l10n);
        return _row(_items[i - 1], l10n);
      },
    );
  }

  static String _who(Map? p) {
    if (p == null) return '';
    final phone = (p['phone'] as String? ?? '').isNotEmpty ? p['phone'] : p['username'];
    final name = p['name'] as String? ?? '';
    return (phone as String? ?? '').isEmpty ? name : '$name ($phone)';
  }

  Widget _row(Map<String, dynamic> c, AppLocalizations l10n) {
    final places = (c['places'] as List? ?? []).join(', ');
    final workers = (c['workers'] as List? ?? []).map((w) => _who(w as Map)).where((s) => s.isNotEmpty).join(', ');
    final createdBy = _who(c['created_by'] as Map?);
    final csr = (c['csr'] as Map?)?['name'] as String? ?? '';
    final type = c['business_type'] as String? ?? '';
    final when = [rrDateTime(c['created']), c['source'] as String? ?? ''].where((s) => s.isNotEmpty).join(' · ');
    Widget line(String text) => Padding(
          padding: const EdgeInsets.only(top: 3),
          child: Text(text, style: RrTone.body(size: 12.5), maxLines: 2, overflow: TextOverflow.ellipsis),
        );
    return InkWell(
      onTap: () => _edit(c), // a row opens Edit company, like the Vehicles list
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 12, 0, 12),
        child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(c['name'] as String? ?? '', style: RrTone.title(size: 14.5), maxLines: 2, overflow: TextOverflow.ellipsis),
              if (type.isNotEmpty) line(type),
              if (places.isNotEmpty) line(l10n.rrCompanyPlaces(places)),
              if (workers.isNotEmpty) line(l10n.rrCompanyWorkers(workers)),
              if (createdBy.isNotEmpty) line(l10n.rrCompanyCreatedBy(createdBy)),
              if (csr.isNotEmpty) line(l10n.rrCompanyCsr(csr)),
              if (when.isNotEmpty) line(when),
            ]),
          ),
          PopupMenuButton<String>(
            icon: const Icon(Icons.more_vert, color: RrTone.slate),
            onSelected: (a) => switch (a) { 'edit' => _edit(c), 'clone' => _clone(c), _ => _delete(c) },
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
