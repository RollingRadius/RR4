import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:image_picker/image_picker.dart';

import 'package:fleet_management/l10n/app_localizations.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/rr_quick_add/add_rr_company_screen.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/rr_records/rr_records_ui.dart';
import 'package:fleet_management/presentation/widgets/rr_login_dialog.dart';
import 'package:fleet_management/presentation/widgets/rr_search_field.dart';
import 'package:fleet_management/providers/auth_provider.dart';
import 'package:fleet_management/providers/rr_sync_provider.dart';

/// RR web's lists for these cards (rrbc-web view-company + dialogs; rrbc-api enum_directory).
const rrCompanyPaperTypes = ['GST', 'PAN', 'FSSAI', 'Tax Declaration Slip'];
const rrCompanyFunctions = ['User Company', 'Insurance Provider', 'Engine Maker'];
const rrPlacePurposes = ['Operational Location', 'Head Office', 'Branch', 'Warehouse', 'Other'];
const rrWorkerPositions = ['Owner', 'Manager', 'Employee', 'Driver', 'Helper'];
const rrPhoneFor = ['Business Contact', 'Company Owner', 'Alternative'];
const _surgeTypes = {'Parcel Sender - Consignor', 'Parcel Sender Agent - Consignor Commission Agent'};

/// Edit company (RR records -> Companies -> a row / its menu's Edit): RR web's Edit company page (md/RR_WEB_SCREENS_ALL_OPTIONS.md
/// 2.4, user 2026-12-10). Cards: Profile (details + logo), Papers, Places with their workers, Phone numbers, Book counter and
/// Surge charge (consignor types only). Every save is RR web's own call (through our backend) and answers with the company
/// reloaded, as RR web's page reloads it. Buttons show for RR web's company_crud roles (PrimaryOwner / CSR / CSR Supervisor).
class RrCompanyEditScreen extends ConsumerStatefulWidget {
  final String companyId;
  const RrCompanyEditScreen({super.key, required this.companyId});

  @override
  ConsumerState<RrCompanyEditScreen> createState() => _RrCompanyEditScreenState();
}

class _RrCompanyEditScreenState extends ConsumerState<RrCompanyEditScreen> {
  Map<String, dynamic>? _c;
  String? _error;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  String get _id => widget.companyId;
  String get _etag => _c?['etag'] as String? ?? '';
  bool get _canEdit {
    final roles = (_c?['company_roles'] as List? ?? []).cast<String>();
    return roles.any((r) => r == 'PrimaryOwner' || r == 'CSR' || r == 'CSR Supervisor');
  }

  Future<void> _load() async {
    setState(() => _error = null);
    try {
      final c = await runRrAction(context, ref, () => ref.read(rrSyncApiProvider).getRrCompany(_id));
      if (mounted) setState(() => _c = c);
    } catch (e) {
      if (mounted) setState(() => _error = ref.read(apiServiceProvider).handleError(e));
    }
  }

  /// Runs one save; the answer is the reloaded company. Returns true when saved (sheets close on true).
  Future<bool> _save(Future<Map<String, dynamic>> Function() call) async {
    if (_busy) return false;
    setState(() => _busy = true);
    try {
      final c = await runRrAction(context, ref, call);
      if (!mounted) return true;
      setState(() => _c = c);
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

  Future<bool> _sure(String question) async =>
      await showDialog<bool>(
        context: context,
        builder: (ctx) {
          final l10n = AppLocalizations.of(ctx);
          return AlertDialog(
            title: Text(l10n.bookingAreYouSure),
            content: Text(question),
            actions: [
              TextButton(onPressed: () => Navigator.pop(ctx, false), child: Text(l10n.commonCancel)),
              TextButton(onPressed: () => Navigator.pop(ctx, true),
                  child: Text(l10n.commonDelete, style: const TextStyle(color: RrTone.error))),
            ],
          );
        },
      ) ==
      true;

  /// A bottom sheet with a form; [onSave] returns true to close it.
  Future<void> _sheet(String title, Widget Function(StateSetter set) body, Future<bool> Function() onSave, {Widget? extra}) {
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
                if (extra != null) Align(alignment: Alignment.centerLeft, child: extra),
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

  InputDecoration _dec(String label) => InputDecoration(
        labelText: label,
        border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
        isDense: true,
      );

  Widget _drop(String label, String? value, List<String> items, String Function(String) text, ValueChanged<String?> onChanged) =>
      DropdownButtonFormField<String>(
        initialValue: value != null && items.contains(value) ? value : null,
        isExpanded: true,
        decoration: _dec(label),
        items: items.map((v) => DropdownMenuItem(value: v, child: Text(text(v), overflow: TextOverflow.ellipsis))).toList(),
        onChanged: onChanged,
      );

  Future<String?> _pickPhoto() async {
    final f = await ImagePicker().pickImage(source: ImageSource.gallery, imageQuality: 85, maxWidth: 2000);
    return f?.path;
  }

  // ── Profile ──────────────────────────────────────────────────────────────────────────────────────────────────────────
  Future<void> _editDetails() async {
    final l10n = AppLocalizations.of(context);
    final c = _c!;
    final name = TextEditingController(text: c['name'] as String? ?? '');
    final web = TextEditingController(text: c['website_address'] as String? ?? '');
    final email = TextEditingController(text: c['email'] as String? ?? '');
    String? type = c['business_type'] as String?;
    String? fn = c['company_functions'] is String ? c['company_functions'] as String : null;
    await _sheet(
      l10n.rrCompanyCardProfile,
      (set) => Column(children: [
        TextField(controller: name, decoration: _dec('${l10n.rrCompanyFieldName} *'),
            inputFormatters: [FilteringTextInputFormatter.allow(RegExp(r'[A-Za-z0-9 \-]')), LengthLimitingTextInputFormatter(100)]),
        const SizedBox(height: 12),
        TextField(controller: web, decoration: _dec(l10n.rrCompanyFieldWebsite), keyboardType: TextInputType.url),
        const SizedBox(height: 12),
        TextField(controller: email, decoration: _dec(l10n.rrCompanyFieldEmail), keyboardType: TextInputType.emailAddress),
        const SizedBox(height: 12),
        _drop(l10n.rrCompanyFieldBusinessType, type, rrCompanyBusinessTypes, (t) => rrBusinessTypeLabel(l10n, t), (v) => set(() => type = v)),
        const SizedBox(height: 12),
        _drop(l10n.rrCompanyFieldFunction, fn, rrCompanyFunctions, (v) => v, (v) => set(() => fn = v)),
      ]),
      () async {
        final site = web.text.replaceAll(' ', ''), mail = email.text.replaceAll(' ', '');
        final problems = [                                        // RR web's profile form + RR's email rule
          if (name.text.trim().isEmpty) l10n.rrQuickAddCompanyNameRequired,
          if (site.isNotEmpty && !_website.hasMatch(site)) l10n.rrCheckWebsite,
          if (mail.isNotEmpty && !_email.hasMatch(mail)) l10n.rrCheckEmail,
        ];
        if (problems.isNotEmpty) {
          _say(problems.join(String.fromCharCode(10)), error: true);
          return false;
        }
        return _save(() => ref.read(rrSyncApiProvider).editRrCompanyDetails(_id, {
              'etag': _etag, 'name': name.text.trim(), 'website_address': web.text.trim(), 'email': email.text.trim(),
              'business_type': type, 'company_functions': fn,
            }));
      },
    );
  }

  Future<void> _changeLogo() async {
    final path = await _pickPhoto();
    if (path == null || !mounted) return;
    await _save(() => ref.read(rrSyncApiProvider).uploadRrCompanyLogo(_id, _etag, path));
  }

  // ── Papers ───────────────────────────────────────────────────────────────────────────────────────────────────────────
  Future<void> _editPaper(Map<String, dynamic>? paper) async {
    final l10n = AppLocalizations.of(context);
    final used = (_c!['identities'] as List? ?? []).map((p) => (p as Map)['id_name']).toSet();
    final free = rrCompanyPaperTypes.where((t) => !used.contains(t)).toList();
    String? type = paper?['id_name'] as String? ?? (free.isEmpty ? null : free.first);
    final number = TextEditingController(text: paper?['number'] as String? ?? '');
    final holder = TextEditingController(text: paper?['id_holder_name'] as String? ?? '');
    String? front, back;
    var removeBack = false;
    String? saved(String side) {
      final ph = (paper?['photos'] as List? ?? []).cast<Map>().where((p) => (p['side'] ?? 'Front') == side && p['photo'] != null).firstOrNull;
      final f = ph?['photo'];
      return f is Map ? f['_id'] as String? : f as String?;               // RR sends the file id, or the embedded file
    }
    final frontSaved = saved('Front'), backSaved = saved('Back');
    final hasBack = backSaved != null;
    Widget photo(String label, String? picked, String? savedId, VoidCallback onPick) => Padding(
          padding: const EdgeInsets.symmetric(vertical: 6),
          child: Row(children: [
            if (picked != null || savedId != null) ...[
              RrPhotoThumb(key: ValueKey(picked ?? savedId), path: picked, rrFileId: picked == null ? savedId : null),
              const SizedBox(width: 12),
            ],
            Expanded(
                child: Text(picked != null ? '$label: ${l10n.rrCompanyPhotoPicked}' : savedId != null ? '$label: ${l10n.rrVehiclePhotoKept}' : label,
                    style: RrTone.body(size: 13.5))),
            TextButton.icon(onPressed: onPick, icon: const Icon(Icons.photo_outlined), label: Text(l10n.rrCompanyPickPhoto)),
          ]),
        );
    await _sheet(
      paper == null ? l10n.rrCompanyAddPaper : '${l10n.commonEdit}: ${paper['id_name']}',
      (set) => Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        if (paper == null)
          _drop(l10n.rrCompanyPaperType, type, free, (v) => v, (v) => set(() => type = v))
        else
          Text(paper['id_name'] as String, style: RrTone.title(size: 15)),
        const SizedBox(height: 12),
        TextField(controller: number, decoration: _dec('${l10n.rrCompanyPaperNumber} *'), textCapitalization: TextCapitalization.characters,
            inputFormatters: [LengthLimitingTextInputFormatter(type == 'GST' ? 15 : type == 'FSSAI' ? 14 : 10)]),
        const SizedBox(height: 12),
        TextField(controller: holder, decoration: _dec(l10n.rrCompanyPaperHolder), inputFormatters: [LengthLimitingTextInputFormatter(200)]),
        const SizedBox(height: 8),
        photo('${l10n.rrCompanyPaperFront}${paper == null ? ' *' : ''}', front, frontSaved, () async {
          final p = await _pickPhoto();
          if (p != null) set(() => front = p);
        }),
        photo(l10n.rrCompanyPaperBack, back, removeBack && back == null ? null : backSaved, () async {
          final p = await _pickPhoto();
          if (p != null) set(() { back = p; removeBack = false; });
        }),
        if (hasBack && back == null)
          CheckboxListTile(
            contentPadding: EdgeInsets.zero,
            value: removeBack,
            onChanged: (v) => set(() => removeBack = v ?? false),
            title: Text(l10n.rrCompanyRemoveBack, style: RrTone.body(size: 13.5)),
          ),
      ]),
      () async {
        final n = number.text.trim().toUpperCase();
        final problems = [                                        // RR's company paper rules (rrbc-api companies hooks)
          if (type == null) l10n.rrCheckPaperType,
          if (n.isEmpty)
            l10n.rrCheckNumber
          else if (type == 'PAN' && !RegExp(r'^[A-Z]{5}[0-9]{4}[A-Z]$').hasMatch(n))
            l10n.rrCheckPan
          else if (type == 'GST' && n.length != 15)
            l10n.rrCheckGst
          else if (type == 'FSSAI' && !RegExp(r'^\d{14}$').hasMatch(n))
            l10n.rrCheckFssai,
          if (paper == null && front == null) l10n.rrCompanyFrontMissing,
        ];
        if (problems.isNotEmpty) {
          _say(problems.join(String.fromCharCode(10)), error: true);
          return false;
        }
        return _save(() => ref.read(rrSyncApiProvider).saveRrCompanyPaper(_id, etag: _etag, idName: type!,
            number: number.text.trim().toUpperCase(), holder: holder.text.trim(), frontPath: front, backPath: back, removeBack: removeBack));
      },
    );
  }

  Future<void> _deletePaper(Map<String, dynamic> paper) async {
    final l10n = AppLocalizations.of(context);
    if (!await _sure(l10n.rrCompanyDeletePaperQuestion(paper['id_name'] as String))) return;
    await _save(() => ref.read(rrSyncApiProvider).deleteRrCompanyPaper(_id, paper['id_name'] as String, _etag));
  }

  // ── Places + workers ─────────────────────────────────────────────────────────────────────────────────────────────────
  String _purposeText(AppLocalizations l10n, String v) => switch (v) {
        'Head Office' => l10n.rrVehiclePurposeHeadOffice,
        'Operational Location' => l10n.rrVehiclePurposeOperational,
        'Branch' => l10n.rrVehiclePurposeBranch,
        'Warehouse' => l10n.rrVehiclePurposeWarehouse,
        _ => l10n.rrVehiclePurposeOther,
      };

  String _positionText(AppLocalizations l10n, String v) => switch (v) {
        'Owner' => l10n.rrPositionOwner,
        'Manager' => l10n.rrPositionManager,
        'Employee' => l10n.rrPositionEmployee,
        'Driver' => l10n.rrPositionDriver,
        'Helper' => l10n.rrPositionHelper,
        _ => v,
      };

  Future<void> _editPlace(Map<String, dynamic>? place) async {
    final l10n = AppLocalizations.of(context);
    String purpose = place?['location_purpose'] as String? ?? 'Operational Location';
    String type = (place?['location_type'] as String?) == 'State' ? 'State' : 'City';
    String? cityId = (place?['city'] as Map?)?['id'] as String?;
    String? stateId = (place?['state'] as Map?)?['id'] as String?;
    final cityCtrl = TextEditingController(text: (place?['city'] as Map?)?['name'] as String? ?? '');
    final stateCtrl = TextEditingController(text: (place?['state'] as Map?)?['name'] as String? ?? '');
    final address = TextEditingController(text: place?['address_line_1'] as String? ?? '');
    final pin = TextEditingController(text: '${place?['pin'] ?? ''}');
    final api = ref.read(rrSyncApiProvider);
    await _sheet(
      place == null ? l10n.rrCompanyAddPlace : l10n.commonEdit,
      (set) => Column(children: [
        _drop('${l10n.rrCompanyPlacePurpose} *', purpose, rrPlacePurposes, (v) => _purposeText(l10n, v), (v) => set(() => purpose = v ?? purpose)),
        const SizedBox(height: 12),
        _drop('${l10n.rrCompanyPlaceType} *', type, const ['City', 'State'],
            (v) => v == 'City' ? l10n.rrCompanyPlaceCity : l10n.rrCompanyPlaceState, (v) => set(() => type = v ?? type)),
        const SizedBox(height: 12),
        if (type == 'City')
          RrSearchField<Map<String, dynamic>>(
            label: '${l10n.rrCompanyPlaceCity} *',
            controller: cityCtrl,
            search: (q) => api.searchRrCities(q),
            itemLabel: (c) => c['name'] as String? ?? '',
            onSelected: (c) => set(() { cityId = c['rr_city_id'] as String?; cityCtrl.text = c['name'] as String? ?? ''; }),
            onCleared: () => set(() => cityId = null),
          )
        else
          RrSearchField<Map<String, dynamic>>(
            label: '${l10n.rrCompanyPlaceState} *',
            controller: stateCtrl,
            search: (q) => api.searchRrStates(q),
            itemLabel: (s) => s['name'] as String? ?? '',
            onSelected: (s) => set(() { stateId = s['rr_state_id'] as String?; stateCtrl.text = s['name'] as String? ?? ''; }),
            onCleared: () => set(() => stateId = null),
          ),
        const SizedBox(height: 12),
        TextField(controller: address, decoration: _dec(l10n.rrCompanyPlaceAddress), inputFormatters: [LengthLimitingTextInputFormatter(200)]),
        const SizedBox(height: 12),
        TextField(controller: pin, decoration: _dec(l10n.rrCompanyPlacePin), keyboardType: TextInputType.number,
            inputFormatters: [FilteringTextInputFormatter.digitsOnly, LengthLimitingTextInputFormatter(6)]),
      ]),
      () async {
        final placeId = type == 'City' ? cityId : stateId;
        final problems = [                                        // RR web's place form (pin: RR web's pin pattern)
          if (placeId == null) type == 'City' ? l10n.rrCompanyPickCity : l10n.rrCompanyPickState,
          if (pin.text.trim().isNotEmpty && !RegExp(r'^[1-9][0-9]{2}\s?[0-9]{3}$').hasMatch(pin.text.trim())) l10n.rrCheckPin,
        ];
        if (problems.isNotEmpty) {
          _say(problems.join(String.fromCharCode(10)), error: true);
          return false;
        }
        final body = {
          'location_purpose': purpose, 'location_type': type, if (type == 'City') 'city_id': cityId, if (type == 'State') 'state_id': stateId,
          'address_line_1': address.text.trim(), 'pin': pin.text.trim(),
        };
        return _save(() => place == null
            ? api.addRrCompanyPlace(_id, body)
            : api.editRrCompanyPlace(_id, place['location_id'] as String, {...body, 'etag': place['etag']}));
      },
      extra: place == null
          ? null
          : TextButton(
              onPressed: () async {
                Navigator.pop(context);
                if (!await _sure(l10n.rrCompanyDeletePlaceQuestion)) return;
                await _save(() => api.deleteRrCompanyPlace(_id, place['location_id'] as String, place['etag'] as String));
              },
              child: Text(l10n.rrCompanyDeletePlace, style: const TextStyle(color: RrTone.error)),
            ),
    );
  }

  Future<void> _addWorker(Map<String, dynamic> place) async {
    final l10n = AppLocalizations.of(context);
    final who = TextEditingController();
    String position = 'Employee';
    await _sheet(
      l10n.rrCompanyAddWorker,
      (set) => Column(children: [
        TextField(controller: who, decoration: _dec('${l10n.rrCompanyWorkerPerson} *'), inputFormatters: [LengthLimitingTextInputFormatter(10)]),
        const SizedBox(height: 12),
        _drop('${l10n.rrCompanyWorkerPosition} *', position, rrWorkerPositions, (v) => _positionText(l10n, v), (v) => set(() => position = v ?? position)),
      ]),
      () async {
        if (who.text.trim().isEmpty) {
          _say(l10n.rrCheckWorkerWho, error: true);
          return false;
        }
        return _save(() => ref.read(rrSyncApiProvider).addRrCompanyWorker(_id, place['location_id'] as String, who.text.trim(), position));
      },
    );
  }

  Future<void> _editWorker(Map<String, dynamic> w) async {
    final l10n = AppLocalizations.of(context);
    final person = w['person'] as Map? ?? {};
    String position = w['position'] as String? ?? 'Employee';
    final api = ref.read(rrSyncApiProvider);
    await _sheet(
      '${person['name'] ?? ''}',
      (set) => _drop('${l10n.rrCompanyWorkerPosition} *', position, rrWorkerPositions, (v) => _positionText(l10n, v), (v) => set(() => position = v ?? position)),
      () => _save(() => api.editRrCompanyWorker(_id, w['worker_record_id'] as String,
          etag: w['etag'] as String, workerUserId: person['user_id'] as String, position: position)),
      extra: TextButton(
        onPressed: () async {
          Navigator.pop(context);
          if (!await _sure(l10n.rrCompanyRemoveWorkerQuestion('${person['name'] ?? ''}'))) return;
          await _save(() => api.deleteRrCompanyWorker(_id, w['worker_record_id'] as String, w['etag'] as String));
        },
        child: Text(l10n.rrCompanyRemoveWorker, style: const TextStyle(color: RrTone.error)),
      ),
    );
  }

  // ── Phone numbers, book counter, surge ───────────────────────────────────────────────────────────────────────────────
  Future<void> _editPhones() async {
    final l10n = AppLocalizations.of(context);
    final rows = (_c!['phone_numbers'] as List? ?? [])
        .map((p) => (TextEditingController(text: '${(p as Map)['number'] ?? ''}'), p['for'] as String? ?? 'Business Contact'))
        .toList();
    final fors = rows.map((r) => r.$2).toList();
    await _sheet(
      l10n.rrCompanyCardPhones,
      (set) => Column(children: [
        for (var i = 0; i < rows.length; i++) ...[
          // the number on its own line: beside the purpose, 10 digits did not fit (phone 2026-12-12)
          Row(children: [
            Expanded(
              child: TextField(controller: rows[i].$1, keyboardType: TextInputType.phone, decoration: _dec('+91'),
                  inputFormatters: [FilteringTextInputFormatter.digitsOnly, LengthLimitingTextInputFormatter(10)]),
            ),
            IconButton(
              tooltip: l10n.commonDelete,
              onPressed: () => set(() { rows.removeAt(i); fors.removeAt(i); }),
              icon: const Icon(Icons.delete_outline, color: RrTone.error),
            ),
          ]),
          const SizedBox(height: 10),
          _drop(l10n.rrCompanyPhoneFor, fors[i], rrPhoneFor, (v) => _phoneForText(l10n, v), (v) => set(() => fors[i] = v ?? fors[i])),
          const Divider(height: 24),
        ],
        Align(
          alignment: Alignment.centerLeft,
          child: TextButton.icon(
            onPressed: () => set(() { rows.add((TextEditingController(), 'Business Contact')); fors.add('Business Contact'); }),
            icon: const Icon(Icons.add),
            label: Text(l10n.rrCompanyAddPhone),
          ),
        ),
      ]),
      () async {
        final out = <Map<String, String>>[];
        final seen = <String>{};
        final problems = <String>[];
        for (var i = 0; i < rows.length; i++) {
          final n = rows[i].$1.text.trim();
          if (!RegExp(r'^\d{10}$').hasMatch(n)) {
            problems.add(l10n.rrCheckPhoneRow(i + 1));
          } else if (!seen.add(n)) {
            problems.add(l10n.rrCheckPhoneTwice(i + 1));
          }
          out.add({'number': n, 'for': fors[i]});
        }
        if (problems.isNotEmpty) {
          _say(problems.join(String.fromCharCode(10)), error: true);
          return false;
        }
        return _save(() => ref.read(rrSyncApiProvider).saveRrCompanyPhones(_id, _etag, out));
      },
    );
  }

  String _phoneForText(AppLocalizations l10n, String v) => switch (v) {
        'Company Owner' => l10n.rrPhoneForOwner,
        'Alternative' => l10n.rrPhoneForAlternative,
        _ => l10n.rrPhoneForBusiness,
      };

  Future<void> _editBookCounter() async {
    final l10n = AppLocalizations.of(context);
    final bc = _c!['book_counter'] as Map? ?? {};
    final bilty = TextEditingController(text: bc['bilty'] as String? ?? '');
    final challan = TextEditingController(text: bc['challan'] as String? ?? '');
    final invoice = TextEditingController(text: bc['invoice'] as String? ?? '');
    await _sheet(
      l10n.rrCompanyCardBookCounter,
      (set) => Column(children: [
        TextField(controller: bilty, decoration: _dec(l10n.rrCompanyBilty), inputFormatters: [LengthLimitingTextInputFormatter(10)]),
        const SizedBox(height: 12),
        TextField(controller: challan, decoration: _dec(l10n.rrCompanyChallan), inputFormatters: [LengthLimitingTextInputFormatter(10)]),
        const SizedBox(height: 12),
        TextField(controller: invoice, decoration: _dec(l10n.rrCompanyInvoice), inputFormatters: [LengthLimitingTextInputFormatter(30)]),
      ]),
      () {
        // As RR web: a cleared box sends '', one that was empty already is left out (null here) and stays as RR has it.
        String? sent(String key, TextEditingController c) {
          final t = c.text.trim();
          return t.isEmpty && bc[key] == null ? null : t;
        }

        return _save(() => ref.read(rrSyncApiProvider).saveRrCompanyBookCounter(_id, _etag,
            bilty: sent('bilty', bilty), challan: sent('challan', challan), invoice: sent('invoice', invoice)));
      },
    );
  }

  Future<void> _editSurge() async {
    final l10n = AppLocalizations.of(context);
    final rate = TextEditingController(text: _c!['surge_charge_rate'] == null ? '' : '${_c!['surge_charge_rate']}');
    await _sheet(
      l10n.rrCompanyCardSurge,
      (set) => TextField(controller: rate, decoration: _dec(l10n.rrCompanySurgeRate),
          keyboardType: const TextInputType.numberWithOptions(decimal: true),
          inputFormatters: [FilteringTextInputFormatter.allow(RegExp(r'^\d*\.?\d{0,2}'))]),
      () => _save(() => ref.read(rrSyncApiProvider).saveRrCompanySurge(_id, _etag, double.tryParse(rate.text.trim()))),
    );
  }

  // ── Layout ───────────────────────────────────────────────────────────────────────────────────────────────────────────
  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final c = _c;
    return Scaffold(
      backgroundColor: RrTone.paper,
      appBar: AppBar(
        title: Text(l10n.rrCompanyEditTitle, style: RrTone.title(size: 17, color: Colors.white)),
        backgroundColor: RrTone.blue,
        foregroundColor: Colors.white,
        bottom: _busy
            ? const PreferredSize(preferredSize: Size.fromHeight(2), child: LinearProgressIndicator(minHeight: 2, color: RrTone.orange))
            : null,
      ),
      body: _error != null
          ? ListView(padding: const EdgeInsets.all(24), children: [
              Text(l10n.rrCompanyLoadFailed(_error!), style: RrTone.body(size: 14)),
              const SizedBox(height: 12),
              Align(alignment: Alignment.centerLeft, child: TextButton(onPressed: _load, child: Text(l10n.commonRetry))),
            ])
          : c == null
              ? const Center(child: CircularProgressIndicator(color: RrTone.blue))
              : RefreshIndicator(
                  onRefresh: _load,
                  child: ListView(padding: EdgeInsets.fromLTRB(12, 12, 12, 32 + MediaQuery.viewPaddingOf(context).bottom), children: [
                    _profile(c, l10n),
                    _papers(c, l10n),
                    _places(c, l10n),
                    _phones(c, l10n),
                    _bookCounter(c, l10n),
                    if (_surgeTypes.contains(c['business_type'])) _surge(c, l10n),
                  ]),
                ),
    );
  }

  Widget _card(String title, List<Widget> children, {VoidCallback? onEdit, IconData editIcon = Icons.edit_outlined, String? editTip}) => Card(
        color: Colors.white,
        elevation: 0,
        margin: const EdgeInsets.only(bottom: 12),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12), side: const BorderSide(color: RrTone.hairline)),
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 8, 8, 14),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Row(children: [
              Expanded(child: Text(title, style: RrTone.title(size: 15.5))),
              if (onEdit != null && _canEdit)
                IconButton(tooltip: editTip ?? AppLocalizations.of(context).commonEdit, onPressed: _busy ? null : onEdit,
                    icon: Icon(editIcon, color: RrTone.blue)),
            ]),
            ...children,
          ]),
        ),
      );

  Widget _line(String label, String value) => Padding(
        padding: const EdgeInsets.only(top: 6, right: 8),
        child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          SizedBox(width: 120, child: Text(label, style: RrTone.body(size: 13))),
          Expanded(child: Text(value.isEmpty ? '—' : value, style: RrTone.body(size: 13.5, color: RrTone.ink))),
        ]),
      );

  Widget _profile(Map<String, dynamic> c, AppLocalizations l10n) {
    final type = c['business_type'] as String? ?? '';
    return _card(l10n.rrCompanyCardProfile, [
      Text(c['name'] as String? ?? '', style: RrTone.title(size: 17)),
      _line(l10n.rrCompanyFieldBusinessType, type.isEmpty ? '' : rrBusinessTypeLabel(l10n, type)),
      _line(l10n.rrCompanyFieldFunction, c['company_functions'] is String ? c['company_functions'] as String : ''),
      _line(l10n.rrCompanyFieldWebsite, c['website_address'] as String? ?? ''),
      _line(l10n.rrCompanyFieldEmail, c['email'] as String? ?? ''),
      _line(l10n.rrCompanyLogo, c['logo_id'] == null ? l10n.rrCompanyLogoNone : l10n.rrCompanyLogoSet),
      if (c['logo_id'] != null)
        Padding(
          padding: const EdgeInsets.only(left: 120, top: 4),
          child: RrPhotoThumb(key: ValueKey(c['logo_id']), rrFileId: c['logo_id'] as String, size: 72),
        ),
      if (_canEdit)
        Padding(
          padding: const EdgeInsets.only(top: 6),
          child: TextButton.icon(onPressed: _busy ? null : _changeLogo, icon: const Icon(Icons.image_outlined), label: Text(l10n.rrCompanyChangeLogo)),
        ),
    ], onEdit: _editDetails);
  }

  Widget _papers(Map<String, dynamic> c, AppLocalizations l10n) {
    final papers = (c['identities'] as List? ?? []).cast<Map>().map((p) => Map<String, dynamic>.from(p)).toList();
    return _card(l10n.rrCompanyCardPapers, [
      if (papers.isEmpty) Padding(padding: const EdgeInsets.only(top: 4), child: Text(l10n.rrCompanyNone, style: RrTone.body())),
      for (final p in papers)
        Padding(
          padding: const EdgeInsets.only(top: 6),
          child: Row(children: [
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text('${p['id_name']}: ${p['number'] ?? ''}', style: RrTone.title(size: 14)),
                if ((p['id_holder_name'] as String? ?? '').isNotEmpty) Text(p['id_holder_name'] as String, style: RrTone.body(size: 12.5)),
                const SizedBox(height: 6),
                Wrap(spacing: 10, runSpacing: 10, children: [
                  for (final ph in (p['photos'] as List? ?? []).cast<Map>())
                    if (_fileId(ph['photo']) != null) RrPhotoThumb(key: ValueKey(_fileId(ph['photo'])), rrFileId: _fileId(ph['photo'])),
                ]),
              ]),
            ),
            if (_canEdit) ...[
              IconButton(tooltip: l10n.commonEdit, onPressed: _busy ? null : () => _editPaper(p), icon: const Icon(Icons.edit_outlined, color: RrTone.blue)),
              IconButton(tooltip: l10n.commonDelete, onPressed: _busy ? null : () => _deletePaper(p), icon: const Icon(Icons.delete_outline, color: RrTone.error)),
            ],
          ]),
        ),
    ], onEdit: papers.length < rrCompanyPaperTypes.length ? () => _editPaper(null) : null, editIcon: Icons.add, editTip: l10n.rrCompanyAddPaper);
  }

  Widget _places(Map<String, dynamic> c, AppLocalizations l10n) {
    final places = (c['places'] as List? ?? []).cast<Map>().map((p) => Map<String, dynamic>.from(p)).toList();
    return _card(l10n.rrCompanyCardPlaces, [
      for (final p in places) _place(p, l10n),
    ], onEdit: () => _editPlace(null), editIcon: Icons.add_location_alt_outlined, editTip: l10n.rrCompanyAddPlace);
  }

  Widget _place(Map<String, dynamic> p, AppLocalizations l10n) {
    final where = [(p['city'] as Map?)?['name'], (p['state'] as Map?)?['name'], (p['country'] as Map?)?['name']]
        .whereType<String>().where((s) => s.isNotEmpty).join(', ');
    final addr = [p['address_line_1'] as String? ?? '', '${p['pin'] ?? ''}'].where((s) => s.isNotEmpty).join(' - ');
    final workers = (p['workers'] as List? ?? []).cast<Map>().map((w) => Map<String, dynamic>.from(w)).toList();
    return Container(
      margin: const EdgeInsets.only(top: 8, right: 8),
      padding: const EdgeInsets.fromLTRB(12, 6, 4, 10),
      decoration: BoxDecoration(color: RrTone.paper, borderRadius: BorderRadius.circular(10)),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text('${_purposeText(l10n, p['location_purpose'] as String? ?? '')}: $where', style: RrTone.title(size: 14)),
              if (addr.isNotEmpty) Text(addr, style: RrTone.body(size: 12.5)),
            ]),
          ),
          if (_canEdit)
            IconButton(tooltip: l10n.commonEdit, onPressed: _busy ? null : () => _editPlace(p), icon: const Icon(Icons.edit_outlined, color: RrTone.blue)),
        ]),
        if (workers.isEmpty) Text(l10n.rrCompanyNoWorkers, style: RrTone.body(size: 12.5)),
        for (final w in workers)
          InkWell(
            onTap: _canEdit && !(w['is_primary'] as bool? ?? false) && !_busy ? () => _editWorker(w) : null,
            child: Padding(
              padding: const EdgeInsets.symmetric(vertical: 5),
              child: Row(children: [
                const Icon(Icons.person_outline, size: 18, color: RrTone.slate),
                const SizedBox(width: 6),
                Expanded(
                  child: Text(
                    '${(w['person'] as Map?)?['name'] ?? ''} (${_who(w['person'] as Map?)}) · ${_positionText(l10n, w['position'] as String? ?? '')}'
                    '${(w['is_primary'] as bool? ?? false) ? ' · ${l10n.rrCompanyPrimary}' : ''}',
                    style: RrTone.body(size: 13, color: RrTone.ink),
                  ),
                ),
              ]),
            ),
          ),
        if (_canEdit)
          TextButton.icon(onPressed: _busy ? null : () => _addWorker(p), icon: const Icon(Icons.person_add_alt_outlined, size: 18), label: Text(l10n.rrCompanyAddWorker)),
      ]),
    );
  }

  /// RR sends a photo as its file id or as the embedded file record.
  static String? _fileId(dynamic photo) => photo is Map ? photo['_id'] as String? : photo as String?;

  // RR web's website pattern (shared-validation.service.ts) and RR's email pattern (rrbc-api settings.py).
  static final _website = RegExp(r'^((ftp|http|https):\/\/)?(www.)?[a-zA-Z0-9_-]+(\.[a-zA-Z]{2,3})+((\/)[\w#]+)*(\/\w+\?[a-zA-Z0-9_]+=\w+(&[a-zA-Z0-9_]+=\w+)*)?$');
  static final _email = RegExp(r'^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$');

  static String _who(Map? p) {
    if (p == null) return '';
    final phone = p['phone'] as String? ?? '';
    return phone.isNotEmpty ? phone : (p['username'] as String? ?? '');
  }

  Widget _phones(Map<String, dynamic> c, AppLocalizations l10n) {
    final phones = (c['phone_numbers'] as List? ?? []).cast<Map>();
    return _card(l10n.rrCompanyCardPhones, [
      if (phones.isEmpty) Padding(padding: const EdgeInsets.only(top: 4), child: Text(l10n.rrCompanyNone, style: RrTone.body())),
      for (final p in phones) _line(_phoneForText(l10n, p['for'] as String? ?? ''), '+${p['country_phone_code'] ?? 91} ${p['number'] ?? ''}'),
    ], onEdit: _editPhones);
  }

  Widget _bookCounter(Map<String, dynamic> c, AppLocalizations l10n) {
    final bc = c['book_counter'] as Map? ?? {};
    return _card(l10n.rrCompanyCardBookCounter, [
      _line(l10n.rrCompanyBilty, bc['bilty'] as String? ?? ''),
      _line(l10n.rrCompanyChallan, bc['challan'] as String? ?? ''),
      _line(l10n.rrCompanyInvoice, bc['invoice'] as String? ?? ''),
    ], onEdit: _editBookCounter);
  }

  Widget _surge(Map<String, dynamic> c, AppLocalizations l10n) => _card(l10n.rrCompanyCardSurge, [
        _line(l10n.rrCompanySurgeRate, c['surge_charge_rate'] == null ? '' : '${c['surge_charge_rate']}'),
      ], onEdit: _editSurge);
}
