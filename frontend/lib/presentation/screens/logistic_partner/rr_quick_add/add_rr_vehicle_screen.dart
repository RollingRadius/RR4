import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:google_fonts/google_fonts.dart';

import 'package:fleet_management/l10n/app_localizations.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/rr_quick_add/create_engine_model_dialog.dart';
import 'package:fleet_management/presentation/widgets/rr_login_dialog.dart';
import 'package:fleet_management/presentation/widgets/rr_search_field.dart';
import 'package:fleet_management/providers/rr_sync_provider.dart';
import 'package:fleet_management/providers/auth_provider.dart';

// RR-blue for header/brand surfaces (matches the RR-ops dashboard these
// quick-add screens are opened from), orange reserved for the primary CTA —
// same blue+orange split used across the rest of the RR-ops UI, instead of
// this screen being all-orange on its own.
const _rrBlue = Color(0xFF1B6CA8);
const _accent = Color(0xFFFF6B00);
const _secondary = Color(0xFF546067);
const _success = Color(0xFF2E7D32);
const _error = Color(0xFFBA1A1A);

TextStyle _manrope({double size = 14, FontWeight weight = FontWeight.w700, Color color = const Color(0xFF191C1E)}) =>
    GoogleFonts.manrope(fontSize: size, fontWeight: weight, color: color);
TextStyle _inter({double size = 13, FontWeight weight = FontWeight.w400, Color color = _secondary}) =>
    GoogleFonts.inter(fontSize: size, fontWeight: weight, color: color);

/// One travel location row of RR web's Add Vehicle form: State or City, a purpose, and the place picked.
class _TravelLocationRow {
  String? type;                         // 'State' | 'City' (stored / sent value)
  String? purpose;                      // RR's purpose value (stored / sent)
  String? placeId;
  final placeCtrl = TextEditingController();
}

/// Quick-add: register a new vehicle directly on RR, with the same form and the same call as RR web's Add Vehicle
/// (add-vehicle.component.ts, user 2026-11-28): owner -> one of HIS companies or none (his own truck) -> engine model
/// -> RC -> body (type, wheels, capacity + unit, axle, length, height) -> travel locations. Writes straight to RR, no
/// local RR4 row.
class AddRrVehicleScreen extends ConsumerStatefulWidget {
  /// Optional pre-fill: the RC typed in the Vehicles search that found nothing.
  final String? initialRc;

  /// "Copy as new vehicle" (RR web's Clone, md/RR_WEB_SCREENS_ALL_OPTIONS.md 1.3): a vehicle's details
  /// (GET /api/rr/records/vehicles/{id}). Copied: model, body, travel places. Left empty: RC and owner, which the new truck
  /// needs its own of (RR web copies the RC too, and RR then refuses it as a duplicate).
  final Map<String, dynamic>? cloneFrom;

  const AddRrVehicleScreen({super.key, this.initialRc, this.cloneFrom});

  @override
  ConsumerState<AddRrVehicleScreen> createState() => _AddRrVehicleScreenState();
}

class _AddRrVehicleScreenState extends ConsumerState<AddRrVehicleScreen> {
  // RR web's lists (add-vehicle.component.ts); the English values are what RR stores.
  static const _ownTruck = '__own_truck__';
  static const _wheelOptions = [4, 6, 8, 10, 12, 14, 16, 18, 22];
  static const _axleTypes = ['Single', 'Double', 'Triple', 'Multiple'];
  static const _locationTypes = ['State', 'City'];
  static const _purposes = ['Head Office', 'Operational Location', 'Branch', 'Warehouse', 'Other'];

  final _formKey = GlobalKey<FormState>();
  final _ownerCtrl = TextEditingController();
  final _engineModelCtrl = TextEditingController();
  final _rcCtrl = TextEditingController();
  final _capacityCtrl = TextEditingController();
  final _lengthCtrl = TextEditingController();
  final _heightCtrl = TextEditingController();

  String? _ownerId;
  String? _engineModelId;
  String _companyChoice = _ownTruck;
  List<Map<String, dynamic>> _companies = [];
  bool _companiesLoading = false;
  String? _bodyType;
  int? _wheels;
  String? _capacityUnit = 'KG';
  String? _axle;
  List<String> _bodyTypes = [];
  List<String> _capacityUnits = ['KG'];
  final List<_TravelLocationRow> _locations = [_TravelLocationRow()];
  bool _submitting = false;

  @override
  void initState() {
    super.initState();
    _rcCtrl.text = (widget.initialRc ?? '').toUpperCase();
    final from = widget.cloneFrom;
    if (from != null) _copyFrom(from);
    WidgetsBinding.instance.addPostFrameCallback((_) => _loadLists());
  }

  void _copyFrom(Map<String, dynamic> from) {
    final model = (from['engine'] as Map?)?['model'] as Map?;
    if (model != null && (model['id'] as String? ?? '').isNotEmpty) {
      _engineModelId = model['id'] as String;
      _engineModelCtrl.text = model['name'] as String? ?? '';
    }
    final body = from['body'] as Map? ?? {};
    String numText(dynamic v) => v is num ? (v == v.roundToDouble() ? '${v.round()}' : '$v') : '';
    _bodyType = body['body_type'] as String?;
    if (_bodyType != null) _bodyTypes = [_bodyType!];          // RR's value is kept even before RR's list arrives
    final wheels = body['number_of_wheels'];
    _wheels = wheels is int && _wheelOptions.contains(wheels) ? wheels : null;
    final axle = body['axle_type'] as String?;
    _axle = _axleTypes.contains(axle) ? axle : null;
    final unit = body['capacity_unit'] as String?;
    if (unit != null && unit.isNotEmpty) {
      _capacityUnit = unit;
      if (!_capacityUnits.contains(unit)) _capacityUnits = [..._capacityUnits, unit];
    }
    _capacityCtrl.text = numText(body['carrying_capacity']);
    _lengthCtrl.text = numText(body['body_length_in_feet']);
    _heightCtrl.text = numText(body['body_height_in_feet']);
    final rows = <_TravelLocationRow>[];
    for (final t in (from['travel_locations'] as List? ?? []).cast<Map>()) {
      final type = t['location_type'] as String?;
      if (!_locationTypes.contains(type)) continue;
      final place = (type == 'City' ? t['city'] : t['state']) as Map?;
      final row = _TravelLocationRow()
        ..type = type
        ..purpose = _purposes.contains(t['location_purpose']) ? t['location_purpose'] as String : null
        ..placeId = place?['id'] as String?;
      row.placeCtrl.text = place?['name'] as String? ?? '';
      rows.add(row);
    }
    if (rows.isNotEmpty) {
      for (final r in _locations) {
        r.placeCtrl.dispose();
      }
      _locations
        ..clear()
        ..addAll(rows);
    }
  }

  Future<void> _loadLists() async {
    final api = ref.read(rrSyncApiProvider);
    try {
      final types = await api.getRrEnum('VehicleBodyTypes');
      final units = await api.getRrEnum('BodyCapacityUnit');
      if (!mounted) return;
      setState(() {
        // A copied vehicle keeps its own body type and unit even if RR's list no longer has them.
        _bodyTypes = [...types, if (_bodyType != null && !types.contains(_bodyType)) _bodyType!];
        if (units.isNotEmpty) {
          final keep = widget.cloneFrom != null && _capacityUnit != null && units.contains(_capacityUnit);
          _capacityUnits = [...units, if (_capacityUnit != null && !units.contains(_capacityUnit)) _capacityUnit!];
          if (!keep && widget.cloneFrom == null) _capacityUnit = units.contains('KG') ? 'KG' : units.first;
        }
      });
    } catch (_) {
      // Lists are optional fields; the form still works without them.
    }
  }

  Future<List<Map<String, dynamic>>> _searchOwners(String q) =>
      runRrAction(context, ref, () => ref.read(rrSyncApiProvider).searchRrUsers(q));

  Future<List<Map<String, dynamic>>> _searchEngineModels(String q) =>
      runRrAction(context, ref, () => ref.read(rrSyncApiProvider).searchVehicleEngineModels(q));

  Future<void> _onOwnerSelected(Map<String, dynamic> owner) async {
    final id = owner['user_id'] as String?;
    setState(() {
      _ownerId = id;
      _ownerCtrl.text = '${owner['name']} (${owner['phone']})';
      _companyChoice = _ownTruck;
      _companies = [];
      _companiesLoading = id != null;
    });
    if (id == null) return;
    try {
      // RR web: only the owner's own companies (GET /get_user_companies)
      final list = await runRrAction(context, ref, () => ref.read(rrSyncApiProvider).getUserCompanies(id));
      if (mounted && _ownerId == id) setState(() => _companies = list);
    } catch (_) {
      // no companies shown: the truck can still be his own
    } finally {
      if (mounted) setState(() => _companiesLoading = false);
    }
  }

  String _axleLabel(String v, AppLocalizations l10n) => switch (v) {
        'Single' => l10n.createTripAxleSingle,
        'Double' => l10n.createTripAxleDouble,
        'Triple' => l10n.createTripAxleTriple,
        'Multiple' => l10n.createTripAxleMultiple,
        _ => v,
      };

  String _typeLabel(String v, AppLocalizations l10n) => v == 'City' ? l10n.rrVehicleLocationCity : l10n.rrVehicleLocationState;

  String _purposeLabel(String v, AppLocalizations l10n) => switch (v) {
        'Head Office' => l10n.rrVehiclePurposeHeadOffice,
        'Operational Location' => l10n.rrVehiclePurposeOperational,
        'Branch' => l10n.rrVehiclePurposeBranch,
        'Warehouse' => l10n.rrVehiclePurposeWarehouse,
        _ => l10n.rrVehiclePurposeOther,
      };

  void _snack(String text, {Color color = _error}) {
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(
      content: Text(text, style: _inter(size: 13, color: Colors.white)),
      backgroundColor: color,
      behavior: SnackBarBehavior.floating,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
    ));
  }

  /// RR web's "Create model": the dialog saves the model in RR (or shows why not); the new model is then picked here
  /// and found by every later search.
  Future<void> _createModel() async {
    final l10n = AppLocalizations.of(context);
    final created = await showDialog<Map<String, dynamic>>(
      context: context,
      barrierDismissible: true,          // a tap outside closes it; the entries stay as a draft for 1 hour
      builder: (_) => CreateEngineModelDialog(initialName: _engineModelId == null ? _engineModelCtrl.text.trim() : ''),
    );
    if (created == null || !mounted) return;
    setState(() {
      _engineModelId = created['engine_model_id'] as String?;
      _engineModelCtrl.text = created['name'] as String? ?? '';
    });
    _snack(l10n.rrModelCreated('${created['name']}'), color: _success);
  }

  Future<void> _submit() async {
    if (!_formKey.currentState!.validate()) return;
    final l10n = AppLocalizations.of(context);
    if (_ownerId == null) return _snack(l10n.rrQuickAddSelectOwner);
    if (_engineModelId == null) return _snack(l10n.rrQuickAddSelectEngineModel);
    // RR web's rule: a row with a type AND a purpose is sent, and it needs its state / city; other rows are skipped.
    final locations = <Map<String, dynamic>>[];
    for (final row in _locations) {
      if (row.type == null || row.purpose == null) continue;
      if (row.placeId == null) {
        return _snack(row.type == 'City' ? l10n.rrVehicleSelectCity : l10n.rrVehicleSelectState);
      }
      locations.add({
        'location_type': row.type,
        'location_purpose': row.purpose,
        if (row.type == 'City') 'city_id': row.placeId else 'state_id': row.placeId,
      });
    }

    setState(() => _submitting = true);
    try {
      final result = await runRrAction(context, ref, () => ref.read(rrSyncApiProvider).createRrVehicle(
            engineModelId: _engineModelId!,
            rcNumber: _rcCtrl.text.trim(),
            ownerUserId: _ownerId!,
            companyId: _companyChoice == _ownTruck ? null : _companyChoice,
            bodyType: _bodyType,
            numberOfWheels: _wheels,
            carryingCapacity: double.tryParse(_capacityCtrl.text.trim()),
            capacityUnit: _capacityUnit,
            axleType: _axle,
            bodyLengthInFeet: double.tryParse(_lengthCtrl.text.trim()),
            bodyHeightInFeet: double.tryParse(_heightCtrl.text.trim()),
            travelLocations: locations,
          ));
      if (!mounted) return;
      _snack(l10n.rrQuickAddVehicleAdded('${result['rc_number']}'), color: _success);
      Navigator.of(context).pop(result);
    } catch (e) {
      if (!mounted) return;
      _snack(ref.read(apiServiceProvider).handleError(e));
    } finally {
      if (mounted) setState(() => _submitting = false);
    }
  }

  @override
  void dispose() {
    _ownerCtrl.dispose();
    _engineModelCtrl.dispose();
    _rcCtrl.dispose();
    _capacityCtrl.dispose();
    _lengthCtrl.dispose();
    _heightCtrl.dispose();
    for (final row in _locations) {
      row.placeCtrl.dispose();
    }
    super.dispose();
  }

  InputDecoration _box(String label) => InputDecoration(
        labelText: label,
        isDense: true,
        errorMaxLines: 3,   // a half-width box cut its message off (phone 2026-12-12)
        border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
      );

  Widget _number(TextEditingController ctrl, String label, {String? Function(String?)? validator}) => TextFormField(
        controller: ctrl,
        keyboardType: const TextInputType.numberWithOptions(decimal: true),
        inputFormatters: [FilteringTextInputFormatter.allow(RegExp(r'^\d{0,5}(\.\d{0,2})?'))],
        decoration: _box(label),
        validator: validator,
      );

  Widget _locationRow(int i, AppLocalizations l10n) {
    final row = _locations[i];
    return Container(
      key: ObjectKey(row),
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(border: Border.all(color: const Color(0xFFECEEF0)), borderRadius: BorderRadius.circular(10)),
      child: Column(children: [
        Row(children: [
          Expanded(
            child: DropdownButtonFormField<String>(
              initialValue: row.type,
              isExpanded: true,
              decoration: _box(l10n.rrVehicleLocationType),
              items: [for (final t in _locationTypes) DropdownMenuItem(value: t, child: Text(_typeLabel(t, l10n)))],
              onChanged: (v) => setState(() { row.type = v; row.placeId = null; row.placeCtrl.clear(); }),
            ),
          ),
          const SizedBox(width: 8),
          Expanded(
            child: DropdownButtonFormField<String>(
              initialValue: row.purpose,
              isExpanded: true,
              decoration: _box(l10n.rrVehicleLocationPurpose),
              items: [
                for (final p in _purposes)
                  DropdownMenuItem(value: p, child: Text(_purposeLabel(p, l10n), overflow: TextOverflow.ellipsis)),
              ],
              onChanged: (v) => setState(() => row.purpose = v),
            ),
          ),
          if (_locations.length > 1)
            IconButton(
              tooltip: l10n.rrVehicleRemoveLocation,
              icon: const Icon(Icons.close, color: _error),
              onPressed: () => setState(() { _locations.removeAt(i).placeCtrl.dispose(); }),
            ),
        ]),
        if (row.type != null) ...[
          const SizedBox(height: 8),
          RrSearchField<Map<String, dynamic>>(
            label: row.type == 'City' ? l10n.rrVehicleLocationCity : l10n.rrVehicleLocationState,
            controller: row.placeCtrl,
            search: (q) => row.type == 'City'
                ? ref.read(rrSyncApiProvider).searchRrCities(q)
                : ref.read(rrSyncApiProvider).searchRrStates(q),
            itemLabel: (c) => c['name'] as String? ?? '',
            onSelected: (c) => setState(() {
              row.placeId = (c['rr_city_id'] ?? c['rr_state_id']) as String?;
              row.placeCtrl.text = c['name'] as String? ?? '';
            }),
            onCleared: () => setState(() => row.placeId = null),
          ),
        ],
      ]),
    );
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return Scaffold(
      appBar: AppBar(
        title: Text(l10n.rrQuickAddVehicleTitle, style: _manrope(size: 17, color: Colors.white)),
        backgroundColor: _rrBlue,
        actions: [
          TextButton.icon(
            onPressed: _submitting ? null : _createModel,
            icon: const Icon(Icons.add, color: Colors.white),
            label: Text(l10n.rrModelCreateButton, style: _inter(size: 13, weight: FontWeight.w600, color: Colors.white)),
          ),
        ],
      ),
      body: SingleChildScrollView(
        // last button above the phone's navigation bar (user's phone 2026-12-11)
        padding: EdgeInsets.fromLTRB(16, 16, 16, 16 + MediaQuery.viewPaddingOf(context).bottom),
        child: Form(
          key: _formKey,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(l10n.rrQuickAddVehicleIntro, style: _inter(size: 13)),
              if (widget.cloneFrom != null) ...[
                const SizedBox(height: 12),
                Container(
                  width: double.infinity,
                  padding: const EdgeInsets.all(12),
                  decoration: BoxDecoration(color: const Color(0xFFFFF4E5), borderRadius: BorderRadius.circular(10)),
                  child: Text(l10n.rrVehicleCopiedFrom('${widget.cloneFrom!['rc_number'] ?? ''}'),
                      style: _inter(size: 13, color: const Color(0xFF5C3A00))),
                ),
              ],
              const SizedBox(height: 20),
              RrSearchField<Map<String, dynamic>>(
                label: l10n.rrQuickAddOwnerPhoneLabel,
                hintText: l10n.rrQuickAddPhoneSearchHint,
                controller: _ownerCtrl,
                keyboardType: TextInputType.phone,
                search: _searchOwners,
                itemLabel: (u) => u['name'] as String? ?? '',
                itemSubtitle: (u) => u['phone'] as String? ?? '',
                onSelected: _onOwnerSelected,
                onCleared: () => setState(() { _ownerId = null; _companies = []; _companyChoice = _ownTruck; }),
              ),
              const SizedBox(height: 16),
              DropdownButtonFormField<String>(
                key: ValueKey('company-$_ownerId-${_companies.length}'),
                initialValue: _companyChoice,
                isExpanded: true,
                decoration: _box(l10n.rrQuickAddCompanyOptional).copyWith(
                  helperText: _ownerId == null ? l10n.rrVehicleOwnerFirst : null,
                  suffixIcon: _companiesLoading
                      ? const Padding(padding: EdgeInsets.all(12), child: SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2)))
                      : null,
                ),
                items: [
                  DropdownMenuItem(value: _ownTruck, child: Text(l10n.createTripOwnTrucksOption, overflow: TextOverflow.ellipsis)),
                  for (final c in _companies)
                    DropdownMenuItem(value: c['rr_company_id'] as String, child: Text(c['name'] as String? ?? '', overflow: TextOverflow.ellipsis)),
                ],
                onChanged: _ownerId == null ? null : (v) => setState(() => _companyChoice = v ?? _ownTruck),
              ),
              const SizedBox(height: 16),
              RrSearchField<Map<String, dynamic>>(
                label: l10n.rrQuickAddEngineModelLabel,
                controller: _engineModelCtrl,
                search: _searchEngineModels,
                itemLabel: (m) => m['name'] as String? ?? '',
                onSelected: (m) => setState(() {
                  _engineModelId = m['engine_model_id'] as String?;
                  _engineModelCtrl.text = m['name'] as String? ?? '';
                }),
                onCleared: () => setState(() { _engineModelId = null; }),
              ),
              const SizedBox(height: 16),
              TextFormField(
                controller: _rcCtrl,
                textCapitalization: TextCapitalization.characters,
                decoration: _box(l10n.rrQuickAddRcNumberLabel),
                validator: (v) => (v == null || v.trim().isEmpty) ? l10n.rrQuickAddRcRequired : null,
              ),
              const SizedBox(height: 24),
              Text(l10n.rrVehicleBodySection, style: _manrope(size: 14, color: _rrBlue)),
              const SizedBox(height: 10),
              DropdownButtonFormField<String>(
                initialValue: _bodyType,
                isExpanded: true,
                decoration: _box(l10n.createTripBodyType),
                items: [for (final t in _bodyTypes) DropdownMenuItem(value: t, child: Text(t))],
                onChanged: (v) => setState(() => _bodyType = v),
              ),
              const SizedBox(height: 12),
              Row(children: [
                Expanded(
                  child: DropdownButtonFormField<int>(
                    initialValue: _wheels,
                    isExpanded: true,
                    decoration: _box(l10n.rrVehicleWheels),
                    items: [for (final w in _wheelOptions) DropdownMenuItem(value: w, child: Text('$w'))],
                    onChanged: (v) => setState(() => _wheels = v),
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: DropdownButtonFormField<String>(
                    initialValue: _axle,
                    isExpanded: true,
                    decoration: _box(l10n.rrVehicleAxle),
                    items: [for (final a in _axleTypes) DropdownMenuItem(value: a, child: Text(_axleLabel(a, l10n)))],
                    onChanged: (v) => setState(() => _axle = v),
                  ),
                ),
              ]),
              const SizedBox(height: 12),
              Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Expanded(
                  flex: 3,
                  child: _number(_capacityCtrl, l10n.rrVehicleCapacity, validator: (v) {
                    final n = double.tryParse((v ?? '').trim());
                    if ((v ?? '').trim().isEmpty) return null;
                    return (n == null || n < 100 || n > 70000) ? l10n.rrVehicleCapacityRange : null;
                  }),
                ),
                const SizedBox(width: 8),
                Expanded(
                  flex: 2,
                  child: DropdownButtonFormField<String>(
                    key: ValueKey('unit-${_capacityUnits.length}'),
                    initialValue: _capacityUnit,
                    isExpanded: true,
                    decoration: _box(l10n.rrVehicleCapacityUnit),
                    items: [for (final u in _capacityUnits) DropdownMenuItem(value: u, child: Text(u))],
                    onChanged: (v) => setState(() => _capacityUnit = v),
                  ),
                ),
              ]),
              const SizedBox(height: 12),
              Row(children: [
                Expanded(child: _number(_lengthCtrl, l10n.rrVehicleLength)),
                const SizedBox(width: 8),
                Expanded(child: _number(_heightCtrl, l10n.rrVehicleHeight)),
              ]),
              const SizedBox(height: 24),
              Text(l10n.rrVehicleTravelSection, style: _manrope(size: 14, color: _rrBlue)),
              const SizedBox(height: 10),
              for (var i = 0; i < _locations.length; i++) _locationRow(i, l10n),
              TextButton.icon(
                onPressed: () => setState(() => _locations.add(_TravelLocationRow())),
                icon: const Icon(Icons.add, color: _rrBlue),
                label: Text(l10n.rrVehicleAddLocation, style: _inter(size: 13, weight: FontWeight.w600, color: _rrBlue)),
              ),
              const SizedBox(height: 24),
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
                      : Text(l10n.rrQuickAddAddVehicleButton, style: _manrope(size: 14, color: Colors.white)),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
