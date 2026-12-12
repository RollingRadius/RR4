import 'dart:convert';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:fleet_management/l10n/app_localizations.dart';
import 'package:fleet_management/presentation/widgets/rr_login_dialog.dart';
import 'package:fleet_management/providers/rr_sync_provider.dart';

const _errorColor = Color(0xFFBA1A1A);

/// RR web's "Create model" form (vehicle-engine-model/manage/manage.component.ts, user 2026-11-28): the same fields
/// and RR's limits. Saving creates the model in RR's `vehicle_engine_models`; the dialog closes with
/// {engine_model_id, name}. When RR refuses (e.g. the name already exists) or cannot be reached, the reason stays shown
/// in the dialog so the user knows what happened. The English values are what RR stores.
/// Draft (user 2026-11-28): closing the dialog without creating (tap outside, Cancel, back) keeps what was entered
/// on the phone for 1 hour and fills it in again next time; a created model removes the draft.
class CreateEngineModelDialog extends ConsumerStatefulWidget {
  static const draftKey = 'rr_create_model_draft';
  static const draftLifetime = Duration(hours: 1);

  final String initialName;
  const CreateEngineModelDialog({super.key, this.initialName = ''});

  @override
  ConsumerState<CreateEngineModelDialog> createState() => _CreateEngineModelDialogState();
}

class _CreateEngineModelDialogState extends ConsumerState<CreateEngineModelDialog> {
  static const _sizes = ['Ultra light', 'Very light', 'Light', 'Medium', 'Heavy', 'Off road'];
  static const _cabins = ['Cabin beside engine', 'Cabin over engine', 'Conventional'];
  static const _modes = ['Road', 'Rail', 'Air', 'Ship'];
  static const _wheels = [4, 6, 8, 10, 12, 14, 16, 18, 22];

  final _formKey = GlobalKey<FormState>();
  late final _nameCtrl = TextEditingController(text: widget.initialName);
  final _weightCtrl = TextEditingController();
  final _ccCtrl = TextEditingController();
  final _hpCtrl = TextEditingController();
  final _torqueCtrl = TextEditingController();
  final _rpmCtrl = TextEditingController();
  final _seatsCtrl = TextEditingController();

  List<Map<String, dynamic>> _makers = [];
  List<String> _emissions = [];
  bool _loadingLists = true;
  String? _maker;
  String? _size;
  String? _cabin;
  String? _mode;
  int? _wheelCount;
  String? _emission;
  bool _saving = false;
  String? _error;
  bool _created = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      await _loadDraft();
      await _loadLists();
    });
  }

  @override
  void dispose() {
    if (!_created) _keepDraft(_draftValues());   // closed without creating: keep what was entered for 1 hour
    for (final c in [_nameCtrl, _weightCtrl, _ccCtrl, _hpCtrl, _torqueCtrl, _rpmCtrl, _seatsCtrl]) {
      c.dispose();
    }
    super.dispose();
  }

  Map<String, dynamic> _draftValues() => {
        'name': _nameCtrl.text, 'maker': _maker, 'size': _size, 'cabin': _cabin, 'mode': _mode,
        'wheels': _wheelCount, 'emission': _emission, 'weight': _weightCtrl.text, 'cc': _ccCtrl.text,
        'hp': _hpCtrl.text, 'torque': _torqueCtrl.text, 'rpm': _rpmCtrl.text, 'seats': _seatsCtrl.text,
      };

  static Future<void> _keepDraft(Map<String, dynamic> values) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final empty = values.values.every((v) => v == null || (v is String && v.trim().isEmpty));
      if (empty) {
        await prefs.remove(CreateEngineModelDialog.draftKey);
      } else {
        await prefs.setString(CreateEngineModelDialog.draftKey,
            jsonEncode({'saved_at': DateTime.now().toUtc().toIso8601String(), 'values': values}));
      }
    } catch (_) {
      // a draft is a convenience only
    }
  }

  Future<void> _loadDraft() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getString(CreateEngineModelDialog.draftKey);
      if (raw == null) return;
      final draft = jsonDecode(raw) as Map<String, dynamic>;
      final at = DateTime.tryParse(draft['saved_at'] as String? ?? '');
      if (at == null || DateTime.now().toUtc().difference(at) > CreateEngineModelDialog.draftLifetime) {
        await prefs.remove(CreateEngineModelDialog.draftKey);      // older than 1 hour: gone
        return;
      }
      final v = Map<String, dynamic>.from(draft['values'] as Map);
      if (!mounted) return;
      setState(() {
        final name = (v['name'] as String? ?? '').trim();
        if (name.isNotEmpty) _nameCtrl.text = name;
        _maker = v['maker'] as String?;
        _size = _sizes.contains(v['size']) ? v['size'] as String : null;
        _cabin = _cabins.contains(v['cabin']) ? v['cabin'] as String : null;
        _mode = _modes.contains(v['mode']) ? v['mode'] as String : null;
        _wheelCount = _wheels.contains(v['wheels']) ? v['wheels'] as int : null;
        _emission = v['emission'] as String?;
        _weightCtrl.text = v['weight'] as String? ?? '';
        _ccCtrl.text = v['cc'] as String? ?? '';
        _hpCtrl.text = v['hp'] as String? ?? '';
        _torqueCtrl.text = v['torque'] as String? ?? '';
        _rpmCtrl.text = v['rpm'] as String? ?? '';
        _seatsCtrl.text = v['seats'] as String? ?? '';
      });
    } catch (_) {
      // a broken draft is ignored
    }
  }

  String _message(Object e) {
    if (e is DioException) {
      final detail = e.response?.data is Map ? (e.response?.data as Map)['detail'] : null;
      if (detail is String && detail.isNotEmpty) return detail;
      if (detail is List && detail.isNotEmpty) return detail.first.toString();
      if (e.response == null) return AppLocalizations.of(context).rrModelNoConnection;
    }
    return AppLocalizations.of(context).rrModelSaveFailed;
  }

  Future<void> _loadLists() async {
    final api = ref.read(rrSyncApiProvider);
    try {
      final makers = await runRrAction(context, ref, api.getEngineMakers);
      final emissions = await api.getRrEnum('VehicleEmissionStandards');
      if (!mounted) return;
      setState(() {
        _makers = makers;
        _emissions = emissions;
        _loadingLists = false;
        // a drafted choice that RR no longer lists is dropped
        if (!_makers.any((m) => m['company_id'] == _maker)) _maker = null;
        if (!_emissions.contains(_emission)) _emission = null;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() { _loadingLists = false; _error = _message(e); });
    }
  }

  Future<void> _save() async {
    setState(() => _error = null);
    if (!_formKey.currentState!.validate()) return;
    final fields = <String, dynamic>{
      'name': _nameCtrl.text.trim(),
      'vehicle_engine_maker': _maker,
      'vehicle_type_by_size': _size,
      'vehicle_type_by_cabin_location': _cabin,
      'vehicle_type_by_mode_of_travel': _mode,
      'number_of_wheels': _wheelCount,
      'emission_standard': _emission,
      if (_weightCtrl.text.trim().isNotEmpty) 'allowed_material_weight_in_kilogram': int.parse(_weightCtrl.text.trim()),
      if (_ccCtrl.text.trim().isNotEmpty) 'engine_capacity_in_cubic_centimeters': int.parse(_ccCtrl.text.trim()),
      if (_hpCtrl.text.trim().isNotEmpty) 'maximum_engine_output_in_horse_power': double.parse(_hpCtrl.text.trim()),
      if (_torqueCtrl.text.trim().isNotEmpty) 'maximum_torque': _torqueCtrl.text.trim(),
      if (_rpmCtrl.text.trim().isNotEmpty) 'maximum_engine_output_rpm': double.parse(_rpmCtrl.text.trim()),
      if (_seatsCtrl.text.trim().isNotEmpty) 'seating_capacity': int.parse(_seatsCtrl.text.trim()),
    };
    setState(() => _saving = true);
    try {
      final created = await runRrAction(context, ref, () => ref.read(rrSyncApiProvider).createVehicleEngineModel(fields));
      _created = true;
      try {
        await (await SharedPreferences.getInstance()).remove(CreateEngineModelDialog.draftKey);   // created: draft gone
      } catch (_) {}
      if (mounted) Navigator.of(context).pop(created);
    } catch (e) {
      if (mounted) setState(() { _saving = false; _error = _message(e); });
    }
  }

  InputDecoration _box(String label) => InputDecoration(
        labelText: label,
        isDense: true,
        errorMaxLines: 3,   // a half-width box cut its message off (phone 2026-12-12)
        border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
      );

  Widget _pick<T>(String label, T? value, List<T> items, String Function(T) text, ValueChanged<T?> onChanged) => Padding(
        padding: const EdgeInsets.only(bottom: 12),
        child: DropdownButtonFormField<T>(
          initialValue: value,
          isExpanded: true,
          decoration: _box('$label *'),
          items: [for (final i in items) DropdownMenuItem(value: i, child: Text(text(i), overflow: TextOverflow.ellipsis))],
          onChanged: onChanged,
          validator: (v) => v == null ? AppLocalizations.of(context).rrModelRequired : null,
        ),
      );

  Widget _number(TextEditingController c, String label, num min, num max, {bool decimal = false}) => Padding(
        padding: const EdgeInsets.only(bottom: 12),
        child: TextFormField(
          controller: c,
          keyboardType: TextInputType.numberWithOptions(decimal: decimal),
          inputFormatters: [FilteringTextInputFormatter.allow(RegExp(decimal ? r'^\d{0,6}(\.\d{0,2})?' : r'^\d{0,6}'))],
          decoration: _box(label),
          validator: (v) {
            final t = (v ?? '').trim();
            if (t.isEmpty) return null;
            final n = num.tryParse(t);
            return (n == null || n < min || n > max) ? AppLocalizations.of(context).rrModelRange('$min', '$max') : null;
          },
        ),
      );

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return AlertDialog(
      title: Text(l10n.rrModelCreateTitle),
      content: SizedBox(
        width: 420,
        child: _loadingLists
            ? const SizedBox(height: 120, child: Center(child: CircularProgressIndicator()))
            : Form(
                key: _formKey,
                child: SingleChildScrollView(
                  child: Column(mainAxisSize: MainAxisSize.min, children: [
                    if (_error != null)
                      Container(
                        width: double.infinity,
                        margin: const EdgeInsets.only(bottom: 12),
                        padding: const EdgeInsets.all(10),
                        decoration: BoxDecoration(color: _errorColor.withValues(alpha: 0.08), borderRadius: BorderRadius.circular(8)),
                        child: Text(_error!, style: const TextStyle(color: _errorColor, fontSize: 13)),
                      ),
                    Padding(
                      padding: const EdgeInsets.only(bottom: 12),
                      child: TextFormField(
                        controller: _nameCtrl,
                        maxLength: 50,
                        decoration: _box('${l10n.rrModelName} *'),
                        validator: (v) => (v ?? '').trim().isEmpty ? l10n.rrModelRequired : null,
                      ),
                    ),
                    _pick<String>(l10n.rrModelMaker, _maker,
                        [for (final m in _makers) m['company_id'] as String],
                        (id) => _makers.firstWhere((m) => m['company_id'] == id)['name'] as String? ?? '',
                        (v) => setState(() => _maker = v)),
                    _pick<String>(l10n.rrModelSize, _size, _sizes, (v) => v, (v) => setState(() => _size = v)),
                    _pick<String>(l10n.rrModelCabin, _cabin, _cabins, (v) => v, (v) => setState(() => _cabin = v)),
                    _pick<String>(l10n.rrModelMode, _mode, _modes, (v) => v, (v) => setState(() => _mode = v)),
                    _pick<int>(l10n.rrVehicleWheels, _wheelCount, _wheels, (v) => '$v', (v) => setState(() => _wheelCount = v)),
                    _pick<String>(l10n.rrModelEmission, _emission, _emissions, (v) => v, (v) => setState(() => _emission = v)),
                    _number(_weightCtrl, l10n.rrModelWeight, 100, 500000),
                    _number(_ccCtrl, l10n.rrModelEngineCc, 50, 10000),
                    _number(_hpCtrl, l10n.rrModelHorsePower, 1, 500, decimal: true),
                    Padding(
                      padding: const EdgeInsets.only(bottom: 12),
                      child: TextFormField(controller: _torqueCtrl, maxLength: 50, decoration: _box(l10n.rrModelTorque)),
                    ),
                    _number(_rpmCtrl, l10n.rrModelRpm, 1, 50000, decimal: true),
                    _number(_seatsCtrl, l10n.rrModelSeats, 2, 20),
                  ]),
                ),
              ),
      ),
      actions: [
        TextButton(onPressed: _saving ? null : () => Navigator.of(context).pop(), child: Text(l10n.commonCancel)),
        FilledButton(
          onPressed: _saving || _loadingLists || _makers.isEmpty ? null : _save,
          child: _saving
              ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white))
              : Text(l10n.rrModelSave),
        ),
      ],
    );
  }
}
