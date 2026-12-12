import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:image_picker/image_picker.dart';

import 'package:fleet_management/l10n/app_localizations.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/rr_records/rr_records_ui.dart';
import 'package:fleet_management/presentation/widgets/rr_login_dialog.dart';
import 'package:fleet_management/presentation/widgets/rr_search_field.dart';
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

/// Edit vehicle (opened from the Vehicles list: a row, or its menu's Edit): one RR web vehicle with every section RR web's
/// Edit page shows, each with its edit button (2026-12-11, user "cant edit vehicle"): verification, body, engine, travel
/// places, papers, insurance, crew, photos - every save is RR web's own PATCH of that section (backend rr_records.py, checked
/// on the local RR web copy) and answers with the vehicle reloaded. The owner is not edited here. Clone and Delete are on the list's row menu, like RR web (user 2026-12-10).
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
  bool _busy = false;

  static const _verifications = ['Verified', 'Not Verified', 'Pending'];
  static const _wheelOptions = [4, 6, 8, 10, 12, 14, 16, 18, 22];
  static const _axleTypes = ['Single', 'Double', 'Triple', 'Multiple'];
  static const _purposes = ['Head Office', 'Operational Location', 'Branch', 'Warehouse', 'Other'];
  static const _paperTypes = ['Registration Certificate', 'PUC Certificate', 'Permit', 'Fitness Certificate'];
  static const _paperLimits = {
    'Registration Certificate': (9, 10), 'PUC Certificate': (1, 20), 'Permit': (1, 20), 'Fitness Certificate': (16, 16),
  };

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  String get _id => widget.vehicleId;

  Future<void> _load() async {
    setState(() => _error = null);
    try {
      final v = await runRrAction(context, ref, () => ref.read(rrSyncApiProvider).getRrVehicle(widget.vehicleId));
      if (mounted) setState(() => _v = v);
    } catch (e) {
      if (mounted) setState(() => _error = ref.read(apiServiceProvider).handleError(e));
    }
  }

  /// One save (RR web's PATCH of that section, through our backend); the answer is the vehicle reloaded. True = saved.
  Future<bool> _save(Future<Map<String, dynamic>> Function() call) async {
    if (_busy) return false;
    setState(() => _busy = true);
    try {
      final v = await runRrAction(context, ref, call);
      if (!mounted) return true;
      setState(() => _v = v);
      _say(AppLocalizations.of(context).rrCompanySaved);
      return true;
    } catch (e) {
      if (mounted) _say(ref.read(apiServiceProvider).handleError(e), error: true);
      return false;
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  /// While an edit sheet is open its errors show inside it (a snack bar would be hidden behind the sheet; user 2026-12-11).
  void Function(String)? _sheetError;

  void _say(String text, {bool error = false}) {
    if (error && _sheetError != null) {
      _sheetError!(text);
      return;
    }
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(text), backgroundColor: error ? RrTone.error : null, behavior: SnackBarBehavior.floating));
  }

  Future<void> _sheet(String title, Widget Function(StateSetter set) body, Future<bool> Function() onSave) {
    String? err;
    return showModalBottomSheet<void>(
        context: context,
        isScrollControlled: true,
        showDragHandle: true,
        backgroundColor: Colors.white,
        builder: (ctx) => StatefulBuilder(builder: (ctx, set) {
          final l10n = AppLocalizations.of(ctx);
          _sheetError = (m) {
            if (ctx.mounted) set(() => err = m);
          };
          return Padding(
            // above the keyboard, or above the phone's navigation bar when the keyboard is closed (user's phone 2026-12-11)
            padding: EdgeInsets.fromLTRB(20, 0, 20, 20 + (MediaQuery.of(ctx).viewInsets.bottom > 0
                ? MediaQuery.of(ctx).viewInsets.bottom
                : MediaQuery.of(ctx).viewPadding.bottom)),
            child: SingleChildScrollView(
              child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, mainAxisSize: MainAxisSize.min, children: [
                Text(title, style: RrTone.title(size: 17)),
                const SizedBox(height: 16),
                body(set),
                const SizedBox(height: 16),
                if (err != null)
                  Container(
                    margin: const EdgeInsets.only(bottom: 12),
                    padding: const EdgeInsets.fromLTRB(12, 10, 12, 10),
                    decoration: BoxDecoration(color: const Color(0xFFFDECEA), borderRadius: BorderRadius.circular(10)),
                    child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      const Icon(Icons.error_outline, color: RrTone.error, size: 20),
                      const SizedBox(width: 8),
                      Expanded(child: Text(err!, style: RrTone.body(size: 13.5, color: RrTone.error, weight: FontWeight.w600))),
                    ]),
                  ),
                Row(children: [
                  const Spacer(),
                  TextButton(onPressed: () => Navigator.pop(ctx), child: Text(l10n.commonCancel)),
                  const SizedBox(width: 8),
                  FilledButton(
                    style: FilledButton.styleFrom(backgroundColor: RrTone.orange),
                    onPressed: () async {
                      set(() => err = null);
                      if (await onSave() && ctx.mounted) Navigator.pop(ctx);
                    },
                    child: Text(l10n.commonSave),
                  ),
                ]),
              ]),
            ),
          );
        }),
      ).whenComplete(() => _sheetError = null);
  }

  InputDecoration _dec(String label) =>
      InputDecoration(labelText: label, isDense: true, border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)));

  Widget _drop<T>(String label, T? value, List<T> items, String Function(T) text, ValueChanged<T?> onChanged) =>
      DropdownButtonFormField<T>(
        initialValue: items.where((i) => i == value).firstOrNull,
        isExpanded: true,
        decoration: _dec(label),
        items: items.map((v) => DropdownMenuItem<T>(value: v, child: Text(text(v), overflow: TextOverflow.ellipsis))).toList(),
        onChanged: onChanged,
      );

  Future<String?> _pickPhoto() async =>
      (await ImagePicker().pickImage(source: ImageSource.gallery, imageQuality: 85, maxWidth: 2000))?.path;

  Future<List<String>> _pickPhotos() async =>
      (await ImagePicker().pickMultiImage(imageQuality: 85, maxWidth: 2000)).map((f) => f.path).toList();

  String _purpose(String? v, AppLocalizations l10n) => switch (v) {
        'Head Office' => l10n.rrVehiclePurposeHeadOffice,
        'Operational Location' => l10n.rrVehiclePurposeOperational,
        'Branch' => l10n.rrVehiclePurposeBranch,
        'Warehouse' => l10n.rrVehiclePurposeWarehouse,
        null => '',
        _ => l10n.rrVehiclePurposeOther,
      };

  String _axle(String v, AppLocalizations l10n) => switch (v) {
        'Single' => l10n.createTripAxleSingle,
        'Double' => l10n.createTripAxleDouble,
        'Triple' => l10n.createTripAxleTriple,
        'Multiple' => l10n.createTripAxleMultiple,
        _ => v,
      };

  // ── Verification ──
  Future<void> _editVerification() async {
    final l10n = AppLocalizations.of(context);
    String? value = _v!['verification'] as String?;
    await _sheet(l10n.rrVehicleVerification,
        (set) => _drop<String>(l10n.rrVehicleVerification, value, _verifications, (v) => v, (v) => set(() => value = v)),
        () async => value != null && await _save(() => ref.read(rrSyncApiProvider).editRrVehicleVerification(_id, value!)));
  }

  // ── Body ──
  Future<void> _editBody() async {
    final l10n = AppLocalizations.of(context);
    final b = _v!['body'] as Map? ?? {};
    final api = ref.read(rrSyncApiProvider);
    var types = <String>[if (b['body_type'] != null) b['body_type'] as String];
    var units = <String>['KG', 'Litres'];
    String? type = b['body_type'] as String?;
    int? wheels = b['number_of_wheels'] is int ? b['number_of_wheels'] as int : null;
    String? axle = b['axle_type'] as String?;
    String unit = b['capacity_unit'] as String? ?? 'KG';
    final cap = TextEditingController(text: _num(b['carrying_capacity']));
    final len = TextEditingController(text: _num(b['body_length_in_feet']));
    final hei = TextEditingController(text: _num(b['body_height_in_feet']));
    var listsAsked = false;
    await _sheet(l10n.rrVehicleSectionBody, (set) {
      if (!listsAsked) {
        listsAsked = true;
        Future(() async {
          try {
            final t = await api.getRrEnum('VehicleBodyTypes');
            final u = await api.getRrEnum('BodyCapacityUnit');
            set(() {
              types = [...t, if (type != null && !t.contains(type)) type!];
              if (u.isNotEmpty) units = [...u, if (!u.contains(unit)) unit];
            });
          } catch (_) {}
        });
      }
      final digits = [FilteringTextInputFormatter.digitsOnly];
      return Column(children: [
        _drop<String>(l10n.rrVehicleBodyType, type, types, (v) => v, (v) => set(() => type = v)),
        const SizedBox(height: 12),
        Row(children: [
          Expanded(child: _drop<int>(l10n.rrVehicleWheels, wheels, _wheelOptions, (v) => '$v', (v) => set(() => wheels = v))),
          const SizedBox(width: 10),
          Expanded(child: _drop<String>(l10n.rrVehicleAxle, axle, _axleTypes, (v) => _axle(v, l10n), (v) => set(() => axle = v))),
        ]),
        const SizedBox(height: 12),
        Row(children: [
          Expanded(
              flex: 3,
              child: TextField(controller: cap, keyboardType: TextInputType.number, inputFormatters: digits,
                  decoration: _dec('${l10n.rrVehicleCapacity} *'))),
          const SizedBox(width: 10),
          Expanded(flex: 2, child: _drop<String>(l10n.rrVehicleCapacityUnit, unit, units, (v) => v, (v) => set(() => unit = v ?? unit))),
        ]),
        const SizedBox(height: 12),
        Row(children: [
          Expanded(
              child: TextField(controller: len, keyboardType: TextInputType.number, inputFormatters: digits,
                  decoration: _dec('${l10n.rrVehicleLengthFt} *'))),
          const SizedBox(width: 10),
          Expanded(
              child: TextField(controller: hei, keyboardType: TextInputType.number, inputFormatters: digits,
                  decoration: _dec('${l10n.rrVehicleHeightFt} *'))),
        ]),
      ]);
    }, () async {
      final c = int.tryParse(cap.text), l = int.tryParse(len.text), h = int.tryParse(hei.text);
      final problems = [                                          // RR's vehicle body rules (rrbc-api schema)
        if (c == null || c < 100 || c > 70000) l10n.rrCheckCapacity,
        if (l == null || l < 4 || l > 64) l10n.rrCheckLength,
        if (h == null || h < 4 || h > 30) l10n.rrCheckHeight,
      ];
      if (problems.isNotEmpty) {
        _say(problems.join(String.fromCharCode(10)), error: true);
        return false;
      }
      return _save(() => api.editRrVehicleBody(_id, {
            'body_type': type, 'number_of_wheels': wheels, 'axle_type': axle, 'carrying_capacity': c, 'capacity_unit': unit,
            'body_length_in_feet': l, 'body_height_in_feet': h,
          }));
    });
  }

  // ── Engine ──
  Future<void> _editEngine() async {
    final l10n = AppLocalizations.of(context);
    final e = _v!['engine'] as Map? ?? {};
    final api = ref.read(rrSyncApiProvider);
    String? modelId = (e['model'] as Map?)?['id'] as String?;
    final model = TextEditingController(text: (e['model'] as Map?)?['name'] as String? ?? '');
    final number = TextEditingController(text: '${e['engine_number'] ?? ''}');
    final year = TextEditingController(text: _num(e['make_year']));
    await _sheet(
        l10n.rrVehicleSectionEngine,
        (set) => Column(children: [
              RrSearchField<Map<String, dynamic>>(
                label: '${l10n.rrVehicleModel} *',
                controller: model,
                search: (q) => runRrAction(context, ref, () => api.searchVehicleEngineModels(q)),
                itemLabel: (m) => m['name'] as String? ?? '',
                onSelected: (m) => set(() {
                  modelId = m['engine_model_id'] as String?;
                  model.text = m['name'] as String? ?? '';
                }),
                onCleared: () => set(() => modelId = null),
              ),
              const SizedBox(height: 12),
              TextField(controller: number, decoration: _dec('${l10n.rrVehicleEngineNumber} *'),
                  textCapitalization: TextCapitalization.characters, inputFormatters: [LengthLimitingTextInputFormatter(11)]),
              const SizedBox(height: 12),
              TextField(controller: year, decoration: _dec(l10n.rrVehicleMakeYear), keyboardType: TextInputType.number,
                  inputFormatters: [FilteringTextInputFormatter.digitsOnly, LengthLimitingTextInputFormatter(4)]),
            ]), () async {
      final y = int.tryParse(year.text);
      final problems = [
        if (modelId == null) model.text.trim().isEmpty ? l10n.rrCheckModelEnter : l10n.rrCheckModelPick,
        if (number.text.trim().isEmpty) l10n.rrCheckEngineNumber,
        if (year.text.isNotEmpty && (y == null || y < 1900 || y > DateTime.now().year)) l10n.rrVehicleMakeYearRange(DateTime.now().year),
      ];
      if (problems.isNotEmpty) {
        _say(problems.join(String.fromCharCode(10)), error: true);
        return false;
      }
      return _save(() => api.editRrVehicleEngine(_id, modelId: modelId!, engineNumber: number.text.trim(), makeYear: y));
    });
  }

  // ── Travel places (whole list) ──
  Future<void> _editTravel() async {
    final l10n = AppLocalizations.of(context);
    final api = ref.read(rrSyncApiProvider);
    final rows = <_TravelRow>[
      for (final t in (_v!['travel_locations'] as List? ?? []).cast<Map>())
        _TravelRow(
          type: t['location_type'] == 'State' ? 'State' : 'City',
          purpose: t['location_purpose'] as String? ?? 'Operational Location',
          placeId: ((t['location_type'] == 'State' ? t['state'] : t['city']) as Map?)?['id'] as String?,
          name: ((t['location_type'] == 'State' ? t['state'] : t['city']) as Map?)?['name'] as String? ?? '',
        ),
    ];
    await _sheet(
        l10n.rrVehicleSectionTravel,
        (set) => Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              for (final r in rows) ...[
                Row(children: [
                  Expanded(
                      child: _drop<String>(l10n.rrVehicleLocationType, r.type, const ['City', 'State'],
                          (v) => v == 'City' ? l10n.rrVehicleLocationCity : l10n.rrVehicleLocationState, (v) => set(() {
                                if (v != null && v != r.type) {
                                  r.type = v;
                                  r.placeId = null;
                                  r.ctrl.clear();
                                }
                              }))),
                  IconButton(tooltip: l10n.rrVehicleRemoveLocation, onPressed: () => set(() => rows.remove(r)),
                      icon: const Icon(Icons.delete_outline, color: RrTone.error)),
                ]),
                const SizedBox(height: 8),
                _drop<String>(l10n.rrVehicleLocationPurpose, r.purpose, _purposes, (v) => _purpose(v, l10n),
                    (v) => set(() => r.purpose = v ?? r.purpose)),
                const SizedBox(height: 8),
                RrSearchField<Map<String, dynamic>>(
                  key: ObjectKey(r),
                  label: '${r.type == 'City' ? l10n.rrVehicleLocationCity : l10n.rrVehicleLocationState} *',
                  controller: r.ctrl,
                  search: (q) => r.type == 'City' ? api.searchRrCities(q) : api.searchRrStates(q),
                  itemLabel: (c) => c['name'] as String? ?? '',
                  onSelected: (c) => set(() {
                    r.placeId = (c['rr_city_id'] ?? c['rr_state_id']) as String?;
                    r.ctrl.text = c['name'] as String? ?? '';
                  }),
                  onCleared: () => set(() => r.placeId = null),
                ),
                const Divider(height: 24),
              ],
              Align(
                alignment: Alignment.centerLeft,
                child: TextButton.icon(
                    onPressed: () => set(() => rows.add(_TravelRow())), icon: const Icon(Icons.add), label: Text(l10n.rrVehicleAddLocation)),
              ),
            ]), () async {
      final seen = <String>{};
      final problems = [
        for (var i = 0; i < rows.length; i++)
          if (rows[i].placeId == null)
            rows[i].type == 'City' ? l10n.rrCheckRowCity(i + 1) : l10n.rrCheckRowState(i + 1)
          else if (!seen.add('${rows[i].type}${rows[i].placeId}'))
            l10n.rrCheckRowTwice(i + 1),
      ];
      if (problems.isNotEmpty) {
        _say(problems.join(String.fromCharCode(10)), error: true);
        return false;
      }
      return _save(() => api.editRrVehicleTravel(_id, [
            for (final r in rows)
              {
                'location_type': r.type, 'location_purpose': r.purpose,
                if (r.type == 'City') 'city_id': r.placeId,
                if (r.type == 'State') 'state_id': r.placeId,
              },
          ]));
    });
  }

  // ── Crew (whole list) ──
  Future<void> _editCrew() async {
    final l10n = AppLocalizations.of(context);
    final api = ref.read(rrSyncApiProvider);
    final rows = <_CrewRow>[
      for (final c in (_v!['crew'] as List? ?? []).cast<Map>())
        _CrewRow(
            position: c['position'] == 'Helper' ? 'Helper' : 'Driver',
            personId: (c['person'] as Map?)?['id'] as String?,
            label: _personText(c['person'] as Map?)),
    ];
    await _sheet(
        l10n.rrVehicleSectionCrew,
        (set) => Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              for (final r in rows) ...[
                Row(children: [
                  Expanded(
                    child: RrSearchField<Map<String, dynamic>>(
                      key: ObjectKey(r),
                      label: '${l10n.rrVehicleOwnerPerson} *',
                      controller: r.ctrl,
                      search: (q) => runRrAction(context, ref, () => api.searchRrUsers(q)),
                      itemLabel: (u) => u['name'] as String? ?? '',
                      itemSubtitle: (u) => u['phone'] as String? ?? '',
                      onSelected: (u) => set(() {
                        r.personId = u['user_id'] as String?;
                        r.ctrl.text = '${u['name']} (${u['phone']})';
                      }),
                      onCleared: () => set(() => r.personId = null),
                    ),
                  ),
                  IconButton(tooltip: l10n.commonDelete, onPressed: () => set(() => rows.remove(r)),
                      icon: const Icon(Icons.delete_outline, color: RrTone.error)),
                ]),
                const SizedBox(height: 8),
                _drop<String>(l10n.rrCompanyWorkerPosition, r.position, const ['Driver', 'Helper'],
                    (v) => v == 'Driver' ? l10n.rrPositionDriver : l10n.rrPositionHelper, (v) => set(() => r.position = v ?? r.position)),
                const Divider(height: 24),
              ],
              Align(
                alignment: Alignment.centerLeft,
                child: TextButton.icon(
                    onPressed: () => set(() => rows.add(_CrewRow())),
                    icon: const Icon(Icons.person_add_alt_outlined),
                    label: Text(l10n.rrVehicleAddCrew)),
              ),
            ]), () async {
      final seen = <String>{};
      final problems = [
        for (var i = 0; i < rows.length; i++)
          if (rows[i].personId == null)
            rows[i].ctrl.text.trim().isEmpty ? l10n.rrCheckPersonEnter(i + 1) : l10n.rrCheckPersonPick(i + 1)
          else if (!seen.add(rows[i].personId!))
            l10n.rrCheckPersonTwice(i + 1),
      ];
      if (problems.isNotEmpty) {
        _say(problems.join(String.fromCharCode(10)), error: true);
        return false;
      }
      return _save(() => api.editRrVehicleCrew(_id, [for (final r in rows) {'worker_id': r.personId, 'position': r.position}]));
    });
  }

  static String _personText(Map? p) => p == null ? '' : [p['name'], if ((p['phone'] ?? '') != '') '(${p['phone']})'].join(' ').trim();

  // ── Papers (one at a time) ──
  Future<void> _editPaper(int? index) async {
    final l10n = AppLocalizations.of(context);
    final papers = (_v!['papers'] as List? ?? []).cast<Map>();
    final paper = index == null ? null : papers[index];
    final taken = papers.map((p) => p['id_name']).toSet();
    final free = _paperTypes.where((t) => t == 'Permit' || !taken.contains(t)).toList();
    String? type = paper?['id_name'] as String? ?? (free.isEmpty ? null : free.first);
    final number = TextEditingController(text: '${paper?['number'] ?? ''}');
    String? keep(String side) =>
        ((paper?['photos'] as List? ?? []).cast<Map>().where((p) => (p['side'] ?? 'Front') == side).firstOrNull)?['file_id'] as String?;
    final frontKeep = keep('Front'), backKeep = keep('Back');
    String? front, back;
    Widget photo(String label, String? picked, String? keepId, VoidCallback onPick) => Padding(
          padding: const EdgeInsets.symmetric(vertical: 6),
          child: Row(children: [
            if (picked != null || keepId != null) ...[
              RrPhotoThumb(key: ValueKey(picked ?? keepId), path: picked, rrFileId: picked == null ? keepId : null),
              const SizedBox(width: 12),
            ],
            Expanded(
                child: Text(
                    picked != null ? '$label: ${l10n.rrCompanyPhotoPicked}' : keepId != null ? '$label: ${l10n.rrVehiclePhotoKept}' : label,
                    style: RrTone.body(size: 13.5))),
            TextButton.icon(onPressed: onPick, icon: const Icon(Icons.photo_outlined), label: Text(l10n.rrCompanyPickPhoto)),
          ]),
        );
    await _sheet(paper == null ? l10n.rrCompanyAddPaper : '${l10n.commonEdit}: ${paper['id_name']}', (set) {
      final lim = _paperLimits[type] ?? (1, 20);
      return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        if (paper == null) _drop<String>(l10n.rrCompanyPaperType, type, free, (v) => v, (v) => set(() => type = v)),
        if (paper == null) const SizedBox(height: 12),
        TextField(controller: number, decoration: _dec('${l10n.rrCompanyPaperNumber} *'), textCapitalization: TextCapitalization.characters,
            inputFormatters: [FilteringTextInputFormatter.allow(RegExp(r'[A-Za-z0-9]')), LengthLimitingTextInputFormatter(lim.$2)]),
        const SizedBox(height: 8),
        photo('${l10n.rrCompanyPaperFront} *', front, frontKeep, () async {
          final p = await _pickPhoto();
          if (p != null) set(() => front = p);
        }),
        photo(l10n.rrCompanyPaperBack, back, backKeep, () async {
          final p = await _pickPhoto();
          if (p != null) set(() => back = p);
        }),
      ]);
    }, () async {
      if (type == null) return false;
      final n = number.text.trim().toUpperCase();
      final lim = _paperLimits[type]!;
      final problems = [
        if (n.isEmpty)
          l10n.rrCheckNumber
        else if (n.length < lim.$1 || n.length > lim.$2)
          l10n.rrVehiclePaperLength(lim.$1 == lim.$2 ? '${lim.$1}' : '${lim.$1}-${lim.$2}')
        else if (type == 'Registration Certificate' && (RegExp(r'^[A-Z]+$').hasMatch(n) || RegExp(r'^\d+$').hasMatch(n)))
          l10n.rrCheckRc,                                         // RR's own RC rule: letters AND digits
        if (front == null && frontKeep == null) l10n.rrCompanyFrontMissing,
      ];
      if (problems.isNotEmpty) {
        _say(problems.join(String.fromCharCode(10)), error: true);
        return false;
      }
      return _save(() => ref.read(rrSyncApiProvider).saveRrVehiclePaper(_id,
          idName: type!, number: n, index: index,
          frontKeepId: front == null ? frontKeep : null, backKeepId: back == null ? backKeep : null, frontPath: front, backPath: back));
    });
  }

  // ── Insurance ──
  Future<void> _editInsurance() async {
    final l10n = AppLocalizations.of(context);
    final ins = _v!['insurance'] as Map? ?? {};
    final api = ref.read(rrSyncApiProvider);
    final policy = TextEditingController(text: '${ins['policy_number'] ?? ''}');
    String? companyId = (ins['insured_by'] as Map?)?['id'] as String?;
    final company = TextEditingController(text: (ins['insured_by'] as Map?)?['name'] as String? ?? '');
    final value = TextEditingController(text: _num(ins['main_declared_value']));
    const currency = 'INR';                                       // INR only (user 2026-12-11; RR web lists INR / USD)
    final now = DateTime.now();
    final today = DateTime(now.year, now.month, now.day);
    DateTime? expiry = rrInsuranceDay(ins['expiry_date']);
    if (expiry != null && expiry.isBefore(today)) expiry = null;
    var files = <String>[];
    await _sheet(
        l10n.rrVehicleSectionInsurance,
        (set) => Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              TextField(controller: policy, decoration: _dec('${l10n.rrVehiclePolicyNumber} *'),
                  inputFormatters: [LengthLimitingTextInputFormatter(60)]),
              const SizedBox(height: 12),
              RrSearchField<Map<String, dynamic>>(
                label: '${l10n.rrVehicleInsuredBy} *',
                controller: company,
                search: (q) => runRrAction(context, ref, () => api.searchRrCompanies(q)),
                itemLabel: (c) => c['name'] as String? ?? '',
                onSelected: (c) => set(() {
                  companyId = c['company_id'] as String?;
                  company.text = c['name'] as String? ?? '';
                }),
                onCleared: () => set(() => companyId = null),
              ),
              const SizedBox(height: 12),
              OutlinedButton.icon(
                onPressed: () async {
                  final d = await showDatePicker(context: context, initialDate: expiry ?? today, firstDate: today, lastDate: DateTime(today.year + 10));
                  if (d != null) set(() => expiry = d);
                },
                icon: const Icon(Icons.event_outlined),
                label: Text('${l10n.rrVehicleValidTill} *: ${expiry == null ? '—' : rrShortDate(expiry!.toIso8601String())}'),
              ),
              const SizedBox(height: 12),
              Row(children: [
                Expanded(
                    flex: 3,
                    child: TextField(controller: value, decoration: _dec('${l10n.rrVehicleDeclaredValue} *'),
                        keyboardType: const TextInputType.numberWithOptions(decimal: true),
                        inputFormatters: [FilteringTextInputFormatter.allow(RegExp(r'^\d*\.?\d{0,2}'))])),
                const SizedBox(width: 10),
                Expanded(
                    flex: 2,
                    child: InputDecorator(decoration: _dec(l10n.rrVehicleCurrency), child: Text(currency, style: RrTone.body(size: 15, color: RrTone.ink)))),
              ]),
              const SizedBox(height: 8),
              if (files.isNotEmpty)
                Wrap(spacing: 10, runSpacing: 10, children: [
                  for (final f in files) RrPhotoThumb(key: ValueKey(f), path: f, onRemove: () => set(() => files = [...files]..remove(f))),
                ])
              else if (ins['photo_ids'] is List && (ins['photo_ids'] as List).isNotEmpty)
                Wrap(spacing: 10, runSpacing: 10, children: [
                  for (final id in (ins['photo_ids'] as List).cast<String>()) RrPhotoThumb(key: ValueKey(id), rrFileId: id),
                ]),
              const SizedBox(height: 4),
              Row(children: [
                Expanded(
                    child: Text(files.isEmpty ? l10n.rrVehicleInsuranceKeepFiles : l10n.rrVehiclePhotoCount(files.length),
                        style: RrTone.body(size: 13))),
                TextButton.icon(
                  onPressed: () async {
                    final p = await _pickPhotos();
                    if (p.isNotEmpty) set(() => files = p.take(10).toList());
                  },
                  icon: const Icon(Icons.photo_library_outlined),
                  label: Text(l10n.rrCompanyPickPhoto),
                ),
              ]),
            ]), () async {
      // RR web's insurance form: every field required, the company picked from RR's list, the end date today or later.
      final v = double.tryParse(value.text.trim());
      final missing = [
        if (policy.text.trim().isEmpty) l10n.rrInsuranceNeedPolicy,
        if (companyId == null) company.text.trim().isEmpty ? l10n.rrInsuranceNeedCompany : l10n.rrInsurancePickCompany,
        if (expiry == null) l10n.rrInsuranceNeedDate,
        if (v == null) l10n.rrInsuranceNeedValue,
      ];
      if (missing.isNotEmpty) {
        _say(missing.join(String.fromCharCode(10)), error: true);
        return false;
      }
      final d = expiry!;
      final day = '${d.year}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';
      return _save(() => api.saveRrVehicleInsurance(_id,
          policyNumber: policy.text.trim(), insuredByCompanyId: companyId!, expiryDate: day, declaredValue: v!, currency: currency,
          filePaths: files));
    });
  }

  // ── Photos (gallery, up to 6) ──
  Future<void> _editGallery() async {
    final l10n = AppLocalizations.of(context);
    final keep = [...(_v!['gallery_ids'] as List? ?? []).cast<String>()];
    final all = [...keep];
    var added = <String>[];
    await _sheet(
        l10n.rrVehicleSectionPhotos,
        (set) => Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              Wrap(spacing: 12, runSpacing: 12, children: [
                for (final id in keep)
                  Semantics(
                    label: l10n.rrVehicleKeepPhoto(all.indexOf(id) + 1),
                    child: RrPhotoThumb(key: ValueKey(id), rrFileId: id, size: 84, onRemove: () => set(() => keep.remove(id))),
                  ),
                for (final p in added) RrPhotoThumb(key: ValueKey(p), path: p, size: 84, onRemove: () => set(() => added = [...added]..remove(p))),
              ]),
              if (keep.length < all.length)
                TextButton(
                  onPressed: () => set(() { keep..clear()..addAll(all); }),
                  child: Text(l10n.rrVehicleUndoRemove(all.length - keep.length)),
                ),
              if (added.isNotEmpty) Text(l10n.rrVehicleNewPhotos(added.length), style: RrTone.body(size: 13.5)),
              Align(
                alignment: Alignment.centerLeft,
                child: TextButton.icon(
                  onPressed: keep.length + added.length >= 6
                      ? null
                      : () async {
                          final p = await _pickPhotos();
                          if (p.isNotEmpty) set(() => added = [...added, ...p].take(6 - keep.length).toList());
                        },
                  icon: const Icon(Icons.add_photo_alternate_outlined),
                  label: Text(l10n.rrVehicleAddPhotos),
                ),
              ),
              Text(l10n.rrVehiclePhotosMax, style: RrTone.body(size: 12)),
            ]), () async {
      if (keep.length + added.length > 6) {
        _say(l10n.rrVehiclePhotosMax, error: true);
        return false;
      }
      return _save(() => ref.read(rrSyncApiProvider).editRrVehicleGallery(_id, keep, added));
    });
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final v = _v;
    return Scaffold(
      backgroundColor: Colors.white,
      appBar: AppBar(
        title: Text(l10n.rrVehicleEditTitle, style: RrTone.title(size: 17, color: Colors.white)),
        backgroundColor: RrTone.blue,
        foregroundColor: Colors.white,
        bottom: _busy
            ? const PreferredSize(preferredSize: Size.fromHeight(2), child: LinearProgressIndicator(minHeight: 2, color: RrTone.orange))
            : null,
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
    VoidCallback? on(VoidCallback f) => _busy ? null : f;
    final canAddPaper = _paperTypes.any((t) => t == 'Permit' || !papers.any((p) => p['id_name'] == t));
    return ListView(
      padding: EdgeInsets.only(bottom: 24 + MediaQuery.viewPaddingOf(context).bottom),   // last section above the navigation bar
      children: [
        Container(
          color: RrTone.paper,
          padding: const EdgeInsets.fromLTRB(16, 18, 8, 18),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            RcPlate(v['rc_number'] as String? ?? widget.rcNumber, large: true),
            const SizedBox(height: 12),
            Text((v['model'] as String? ?? '').isEmpty ? '—' : v['model'] as String, style: RrTone.title(size: 17)),
            const SizedBox(height: 6),
            Row(children: [
              Expanded(
                child: Wrap(spacing: 14, runSpacing: 4, crossAxisAlignment: WrapCrossAlignment.center, children: [
                  RrVerificationText(v['verification'] as String? ?? ''),
                  if (v['created_at'] != null) Text(l10n.rrVehicleAddedOn(rrShortDate(v['created_at'])), style: RrTone.body(size: 12)),
                ]),
              ),
              TextButton.icon(
                  onPressed: on(_editVerification),
                  icon: const Icon(Icons.verified_outlined, size: 18),
                  label: Text(l10n.rrVehicleVerification)),
            ]),
          ]),
        ),
        _Section(l10n.rrVehicleSectionOwner, [
          _Line(l10n.rrVehicleOwnerPerson, [owner['name'], if ((owner['phone'] ?? '') != '') '(${owner['phone']})'].join(' ').trim()),
          _Line(l10n.rrVehicleCompany, company?['name'] as String? ?? l10n.rrVehicleOwnTruck),
        ]),
        _Section(l10n.rrVehicleSectionBody, onEdit: on(_editBody), [
          _Line(l10n.rrVehicleBodyType, body['body_type'] as String? ?? ''),
          _Line(l10n.rrVehicleWheels, _num(body['number_of_wheels'])),
          _Line(l10n.rrVehicleAxle, body['axle_type'] as String? ?? ''),
          _Line(l10n.rrVehicleCapacity, capacity),
          _Line(l10n.rrVehicleLengthFt, _num(body['body_length_in_feet'])),
          _Line(l10n.rrVehicleHeightFt, _num(body['body_height_in_feet'])),
        ]),
        _Section(l10n.rrVehicleSectionEngine, onEdit: on(_editEngine), [
          _Line(l10n.rrVehicleModel, (engine['model'] as Map?)?['name'] as String? ?? ''),
          _Line(l10n.rrVehicleEngineNumber, '${engine['engine_number'] ?? ''}'),
          _Line(l10n.rrVehicleMakeYear, _num(engine['make_year'])),
        ]),
        _Section(
            l10n.rrVehicleSectionTravel,
            onEdit: on(_editTravel),
            travel.isEmpty
                ? [_Empty(none)]
                : [
                    for (final t in travel)
                      _Line(_purpose(t['location_purpose'] as String?, l10n),
                          ((t['location_type'] == 'City' ? t['city'] : t['state']) as Map?)?['name'] as String? ?? ''),
                  ]),
        _Section(
            l10n.rrVehicleSectionPapers,
            onEdit: canAddPaper ? on(() => _editPaper(null)) : null,
            editIcon: Icons.add,
            editTip: l10n.rrCompanyAddPaper,
            [
              if (papers.isEmpty) _Empty(none),
              for (var i = 0; i < papers.length; i++) ...[
                _Line('${papers[i]['id_name'] ?? ''}', '${papers[i]['number'] ?? ''}',
                    note: (papers[i]['photo_count'] ?? 0) == 0 ? l10n.rrVehicleNoPhoto : null, onEdit: on(() => _editPaper(i))),
                _Thumbs([for (final ph in (papers[i]['photos'] as List? ?? []).cast<Map>()) ph['file_id'] as String?]),
              ],
            ]),
        _Section(
            l10n.rrVehicleSectionInsurance,
            onEdit: on(_editInsurance),
            ins == null
                ? [_Empty(none)]
                : [
                    _Line(l10n.rrVehiclePolicyNumber, '${ins['policy_number'] ?? ''}'),
                    _Line(l10n.rrVehicleInsuredBy, (ins['insured_by'] as Map?)?['name'] as String? ?? ''),
                    _Line(l10n.rrVehicleValidTill, rrShortDate(ins['expiry_date'])),
                    _Line(l10n.rrVehicleDeclaredValue, [_num(ins['main_declared_value']), ins['currency'] ?? ''].join(' ').trim()),
                    _Thumbs([for (final id in (ins['photo_ids'] as List? ?? [])) id as String?]),
                  ]),
        _Section(l10n.rrVehicleSectionCrew, onEdit: on(_editCrew),
            crew.isEmpty ? [_Empty(none)] : [for (final c in crew) _Line('${c['position'] ?? ''}', _personText(c['person'] as Map?))]),
        _Section(l10n.rrVehicleSectionPhotos, onEdit: on(_editGallery), [
          if ((v['gallery_ids'] as List? ?? []).isEmpty) _Empty(none) else _Thumbs([for (final id in v['gallery_ids'] as List) id as String?], size: 84),
        ]),
      ],
    );
  }
}

/// The day shown for RR's insurance end date - the same calendar day the page shows (RR web's picker stores the picked day at
/// 18:30 UTC, so its UTC date is the picked day).
DateTime? rrInsuranceDay(dynamic stored) {
  if (stored == null) return null;
  final shown = rrShortDate(stored);
  final m = RegExp(r'^(\d{2})/(\d{2})/(\d{4})$').firstMatch(shown);
  return m == null ? null : DateTime(int.parse(m[3]!), int.parse(m[2]!), int.parse(m[1]!));
}

class _TravelRow {
  String type, purpose;
  String? placeId;
  final TextEditingController ctrl;
  _TravelRow({this.type = 'City', this.purpose = 'Operational Location', this.placeId, String name = ''})
      : ctrl = TextEditingController(text: name);
}

class _CrewRow {
  String position;
  String? personId;
  final TextEditingController ctrl;
  _CrewRow({this.position = 'Driver', this.personId, String label = ''}) : ctrl = TextEditingController(text: label);
}

class _Section extends StatelessWidget {
  final String title;
  final List<Widget> children;
  final VoidCallback? onEdit;
  final IconData editIcon;
  final String? editTip;
  const _Section(this.title, this.children, {this.onEdit, this.editIcon = Icons.edit_outlined, this.editTip});

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.fromLTRB(16, 10, 8, 0),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            Expanded(child: Text(title, style: RrTone.title(size: 15))),
            if (onEdit != null)
              IconButton(tooltip: editTip ?? AppLocalizations.of(context).commonEdit, onPressed: onEdit,
                  icon: Icon(editIcon, color: RrTone.blue))
            else
              const SizedBox(height: 48),
          ]),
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
  final VoidCallback? onEdit;
  const _Line(this.label, this.value, {this.note, this.onEdit});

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
          if (onEdit != null)
            IconButton(
              tooltip: AppLocalizations.of(context).commonEdit,
              visualDensity: VisualDensity.compact,
              onPressed: onEdit,
              icon: const Icon(Icons.edit_outlined, size: 20, color: RrTone.blue),
            ),
        ]),
      );
}

/// The uploaded photos of a paper / the insurance / the gallery, as thumbnails (tap = full screen; user 2026-12-11).
class _Thumbs extends StatelessWidget {
  final List<String?> ids;
  final double size;
  const _Thumbs(this.ids, {this.size = 64});

  @override
  Widget build(BuildContext context) {
    final list = ids.whereType<String>().where((s) => s.isNotEmpty).toList();
    if (list.isEmpty) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(left: 128, top: 2, bottom: 8),
      child: Wrap(spacing: 10, runSpacing: 10, children: [for (final id in list) RrPhotoThumb(key: ValueKey(id), rrFileId: id, size: size)]),
    );
  }
}

class _Empty extends StatelessWidget {
  final String text;
  const _Empty(this.text);

  @override
  Widget build(BuildContext context) =>
      Padding(padding: const EdgeInsets.symmetric(vertical: 5), child: Text(text, style: RrTone.body(size: 13.5)));
}
