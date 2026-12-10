import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'package:fleet_management/l10n/app_localizations.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/rr_quick_add/add_rr_vehicle_screen.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/rr_records/rr_records_ui.dart';
import 'package:fleet_management/presentation/widgets/rr_login_dialog.dart';
import 'package:fleet_management/providers/auth_provider.dart';
import 'package:fleet_management/providers/rr_sync_provider.dart';

/// RR's dates come as "Thu, 10 Dec 2027 00:00:00 GMT" (Eve) or ISO text; shown as dd/MM/yyyy. Unknown text is shown as is.
String rrShortDate(dynamic value) {
  if (value == null) return '';
  final text = '$value';
  var d = DateTime.tryParse(text);
  if (d == null) {
    final m = RegExp(r'(\d{1,2}) (\w{3}) (\d{4})').firstMatch(text);
    const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    if (m != null && months.contains(m[2])) d = DateTime(int.parse(m[3]!), months.indexOf(m[2]!) + 1, int.parse(m[1]!));
  }
  if (d == null) return text;
  return '${d.day.toString().padLeft(2, '0')}/${d.month.toString().padLeft(2, '0')}/${d.year}';
}

String _num(dynamic v) {
  if (v == null) return '';
  if (v is num) return v == v.roundToDouble() ? '${v.round()}' : '$v';
  return '$v';
}

/// One RR web vehicle, every section RR web's Edit shows (read-only in this step), and "Copy as new vehicle" (RR web's
/// Clone: the Add form filled with the model, body and travel places; RC and owner left for the new truck).
class RrVehicleDetailsScreen extends ConsumerStatefulWidget {
  final String vehicleId;
  final String rcNumber;
  const RrVehicleDetailsScreen({super.key, required this.vehicleId, required this.rcNumber});

  @override
  ConsumerState<RrVehicleDetailsScreen> createState() => _RrVehicleDetailsScreenState();
}

class _RrVehicleDetailsScreenState extends ConsumerState<RrVehicleDetailsScreen> {
  Map<String, dynamic>? _v;
  String? _error;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  Future<void> _load() async {
    setState(() => _error = null);
    try {
      final v = await runRrAction(context, ref, () => ref.read(rrSyncApiProvider).getRrVehicle(widget.vehicleId));
      if (mounted) setState(() => _v = v);
    } catch (e) {
      if (mounted) setState(() => _error = ref.read(apiServiceProvider).handleError(e));
    }
  }

  Future<void> _copyAsNew() async {
    final created = await Navigator.of(context).push<Object?>(
        MaterialPageRoute(builder: (_) => AddRrVehicleScreen(cloneFrom: _v)));
    if (created != null && mounted) Navigator.of(context).pop(created);    // back to the list, which shows the new truck
  }

  String _purpose(String? v, AppLocalizations l10n) => switch (v) {
        'Head Office' => l10n.rrVehiclePurposeHeadOffice,
        'Operational Location' => l10n.rrVehiclePurposeOperational,
        'Branch' => l10n.rrVehiclePurposeBranch,
        'Warehouse' => l10n.rrVehiclePurposeWarehouse,
        null => '',
        _ => l10n.rrVehiclePurposeOther,
      };

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final v = _v;
    return Scaffold(
      backgroundColor: Colors.white,
      appBar: AppBar(
        title: Text(RcPlate.grouped(widget.rcNumber), style: RrTone.title(size: 17, color: Colors.white)),
        backgroundColor: RrTone.blue,
        foregroundColor: Colors.white,
      ),
      bottomNavigationBar: v == null
          ? null
          : SafeArea(
              child: Padding(
                padding: const EdgeInsets.fromLTRB(16, 8, 16, 12),
                child: FilledButton.icon(
                  onPressed: _copyAsNew,
                  style: FilledButton.styleFrom(backgroundColor: RrTone.orange, padding: const EdgeInsets.symmetric(vertical: 14)),
                  icon: const Icon(Icons.content_copy_outlined),
                  label: Text(l10n.rrVehicleCopyAsNew, style: RrTone.title(size: 14, color: Colors.white)),
                ),
              ),
            ),
      body: _error != null
          ? Padding(
              padding: const EdgeInsets.all(24),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(l10n.rrVehicleLoadFailed(_error!), style: RrTone.body(size: 14)),
                const SizedBox(height: 12),
                TextButton(onPressed: _load, child: Text(l10n.commonRetry)),
              ]),
            )
          : v == null
              ? const Center(child: CircularProgressIndicator(color: RrTone.blue))
              : RefreshIndicator(onRefresh: _load, child: _body(v, l10n)),
    );
  }

  Widget _body(Map<String, dynamic> v, AppLocalizations l10n) {
    final owner = v['owner'] as Map? ?? {};
    final company = v['company'] as Map?;
    final engine = v['engine'] as Map? ?? {};
    final body = v['body'] as Map? ?? {};
    final ins = v['insurance'] as Map?;
    final papers = (v['papers'] as List? ?? []).cast<Map>();
    final crew = (v['crew'] as List? ?? []).cast<Map>();
    final travel = (v['travel_locations'] as List? ?? []).cast<Map>();
    final none = l10n.rrVehicleNone;
    final capacity = [_num(body['carrying_capacity']), body['capacity_unit'] ?? ''].where((s) => '$s'.isNotEmpty).join(' ');
    return ListView(
      padding: const EdgeInsets.only(bottom: 24),
      children: [
        Container(
          color: RrTone.paper,
          padding: const EdgeInsets.fromLTRB(16, 18, 16, 18),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            RcPlate(v['rc_number'] as String? ?? widget.rcNumber, large: true),
            const SizedBox(height: 12),
            Text((v['model'] as String? ?? '').isEmpty ? '—' : v['model'] as String, style: RrTone.title(size: 17)),
            const SizedBox(height: 6),
            Wrap(spacing: 14, runSpacing: 4, crossAxisAlignment: WrapCrossAlignment.center, children: [
              RrVerificationText(v['verification'] as String? ?? ''),
              if (v['created_at'] != null) Text(l10n.rrVehicleAddedOn(rrShortDate(v['created_at'])), style: RrTone.body(size: 12)),
            ]),
          ]),
        ),
        _Section(l10n.rrVehicleSectionOwner, [
          _Line(l10n.rrVehicleOwnerPerson, [owner['name'], if ((owner['phone'] ?? '') != '') '(${owner['phone']})'].join(' ').trim()),
          _Line(l10n.rrVehicleCompany, company?['name'] as String? ?? l10n.rrVehicleOwnTruck),
        ]),
        _Section(l10n.rrVehicleSectionBody, [
          _Line(l10n.rrVehicleBodyType, body['body_type'] as String? ?? ''),
          _Line(l10n.rrVehicleWheels, _num(body['number_of_wheels'])),
          _Line(l10n.rrVehicleAxle, body['axle_type'] as String? ?? ''),
          _Line(l10n.rrVehicleCapacity, capacity),
          _Line(l10n.rrVehicleLengthFt, _num(body['body_length_in_feet'])),
          _Line(l10n.rrVehicleHeightFt, _num(body['body_height_in_feet'])),
        ]),
        _Section(l10n.rrVehicleSectionEngine, [
          _Line(l10n.rrVehicleModel, (engine['model'] as Map?)?['name'] as String? ?? ''),
          _Line(l10n.rrVehicleEngineNumber, '${engine['engine_number'] ?? ''}'),
          _Line(l10n.rrVehicleMakeYear, _num(engine['make_year'])),
        ]),
        _Section(l10n.rrVehicleSectionTravel, travel.isEmpty
            ? [_Empty(none)]
            : [
                for (final t in travel)
                  _Line(_purpose(t['location_purpose'] as String?, l10n),
                      ((t['location_type'] == 'City' ? t['city'] : t['state']) as Map?)?['name'] as String? ?? ''),
              ]),
        _Section(l10n.rrVehicleSectionPapers, papers.isEmpty
            ? [_Empty(none)]
            : [
                for (final p in papers)
                  _Line('${p['id_name'] ?? ''}', '${p['number'] ?? ''}',
                      note: (p['photo_count'] ?? 0) == 0 ? l10n.rrVehicleNoPhoto : l10n.rrVehiclePhotoCount(p['photo_count'] as int)),
              ]),
        _Section(l10n.rrVehicleSectionInsurance, ins == null
            ? [_Empty(none)]
            : [
                _Line(l10n.rrVehiclePolicyNumber, '${ins['policy_number'] ?? ''}'),
                _Line(l10n.rrVehicleInsuredBy, (ins['insured_by'] as Map?)?['name'] as String? ?? ''),
                _Line(l10n.rrVehicleValidTill, rrShortDate(ins['expiry_date'])),
                _Line(l10n.rrVehicleDeclaredValue, [_num(ins['main_declared_value']), ins['currency'] ?? ''].join(' ').trim(),
                    note: (ins['photo_count'] ?? 0) == 0 ? null : l10n.rrVehiclePhotoCount(ins['photo_count'] as int)),
              ]),
        _Section(l10n.rrVehicleSectionCrew, crew.isEmpty
            ? [_Empty(none)]
            : [
                for (final c in crew)
                  _Line('${c['position'] ?? ''}',
                      [(c['person'] as Map?)?['name'], if (((c['person'] as Map?)?['phone'] ?? '') != '') '(${(c['person'] as Map)['phone']})']
                          .join(' ')
                          .trim()),
              ]),
        _Section(l10n.rrVehicleSectionPhotos, [
          _Empty((v['gallery_count'] ?? 0) == 0 ? none : l10n.rrVehiclePhotoCount(v['gallery_count'] as int)),
        ]),
      ],
    );
  }
}

class _Section extends StatelessWidget {
  final String title;
  final List<Widget> children;
  const _Section(this.title, this.children);

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.fromLTRB(16, 18, 16, 0),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(title, style: RrTone.title(size: 15)),
          const SizedBox(height: 6),
          ...children,
          const Padding(padding: EdgeInsets.only(top: 12), child: Divider(height: 1, thickness: 1, color: RrTone.hairline)),
        ]),
      );
}

/// A label / value line; empty values show a dash so a missing field is visible.
class _Line extends StatelessWidget {
  final String label;
  final String value;
  final String? note;
  const _Line(this.label, this.value, {this.note});

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.symmetric(vertical: 5),
        child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          SizedBox(width: 128, child: Text(label, style: RrTone.body(size: 13))),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(value.isEmpty ? '—' : value, style: RrTone.body(size: 14, color: RrTone.ink, weight: FontWeight.w500)),
              if (note != null) Text(note!, style: RrTone.body(size: 12)),
            ]),
          ),
        ]),
      );
}

class _Empty extends StatelessWidget {
  final String text;
  const _Empty(this.text);

  @override
  Widget build(BuildContext context) =>
      Padding(padding: const EdgeInsets.symmetric(vertical: 5), child: Text(text, style: RrTone.body(size: 13.5)));
}
