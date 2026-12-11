import 'dart:async';
import 'dart:io';
import 'dart:typed_data';

import 'package:dio/dio.dart';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:google_fonts/google_fonts.dart';

import 'package:fleet_management/l10n/app_localizations.dart';
import 'package:fleet_management/presentation/widgets/rr_login_dialog.dart';
import 'package:fleet_management/providers/auth_provider.dart';

/// Shared look of the RR records screens (Vehicles, Companies, Drivers; Truck hire reuses its own list) - md/RR_QUICK_ADD_REDESIGN_PLAN.md
/// section 4: RR blue bar, orange only for the one main action (Add), flat rows split by a hairline, the RC drawn as a number plate.
class RrTone {
  static const blue = Color(0xFF1B6CA8);
  static const orange = Color(0xFFFF6B00);
  static const ink = Color(0xFF1E2A33);
  static const slate = Color(0xFF5C6B77);
  static const paper = Color(0xFFF6F8FA);
  static const hairline = Color(0xFFE3E7EB);
  static const plate = Color(0xFFF7C948);
  static const error = Color(0xFFBA1A1A);

  static TextStyle title({double size = 15, FontWeight weight = FontWeight.w700, Color color = ink}) =>
      GoogleFonts.manrope(fontSize: size, fontWeight: weight, color: color);
  static TextStyle body({double size = 13, FontWeight weight = FontWeight.w400, Color color = slate}) =>
      GoogleFonts.inter(fontSize: size, fontWeight: weight, color: color);
}

/// An RC number drawn as an Indian commercial number plate: yellow, thin dark border, grouped "UP 35 AT 1113".
class RcPlate extends StatelessWidget {
  final String rc;
  /// The details screen's bigger plate.
  final bool large;
  const RcPlate(this.rc, {super.key, this.large = false});

  static String grouped(String rc) {
    final clean = rc.toUpperCase().replaceAll(RegExp(r'[^A-Z0-9]'), '');
    final m = RegExp(r'^([A-Z]{2})(\d{1,2})([A-Z]{0,3})(\d{1,4})$').firstMatch(clean);
    if (m == null) return clean.isEmpty ? rc : clean;
    return [m[1], m[2], m[3], m[4]].where((g) => g != null && g.isNotEmpty).join(' ');
  }

  @override
  Widget build(BuildContext context) {
    return Semantics(
      label: rc,
      excludeSemantics: true,
      child: Container(
        constraints: BoxConstraints(minWidth: large ? 150 : 116),
        padding: EdgeInsets.symmetric(horizontal: large ? 12 : 8, vertical: large ? 7 : 5),
        decoration: BoxDecoration(
          color: RrTone.plate,
          border: Border.all(color: RrTone.ink, width: 1.4),
          borderRadius: BorderRadius.circular(4),
        ),
        child: Text(
          grouped(rc),
          textAlign: TextAlign.center,
          style: GoogleFonts.manrope(fontSize: large ? 19 : 13.5, fontWeight: FontWeight.w800, color: RrTone.ink, letterSpacing: large ? 1.6 : 1.1),
        ),
      ),
    );
  }
}

/// One RR records screen: a search box on top, results as flat rows, and the record's Add form behind the orange button.
/// Searching waits for [minChars] and a short pause in typing; an older answer never replaces a newer one.
class RrRecordSearchScreen extends ConsumerStatefulWidget {
  final String title;
  final String hint;
  final int minChars;
  final TextInputType keyboardType;
  final TextCapitalization capitalization;
  final Future<List<Map<String, dynamic>>> Function(WidgetRef ref, String query) search;
  final Widget Function(BuildContext context, Map<String, dynamic> item) rowBuilder;
  final String addLabel;
  final IconData addIcon;
  /// The Add form, given what was typed in the search box (the Add screens pop with the new record, or null).
  final Widget Function(String query) addScreen;
  /// RR's search returns at most this many; the screen says so when the list is full.
  final int? maxResults;

  const RrRecordSearchScreen({
    super.key,
    required this.title,
    required this.hint,
    required this.search,
    required this.rowBuilder,
    required this.addLabel,
    required this.addIcon,
    required this.addScreen,
    this.minChars = 2,
    this.keyboardType = TextInputType.text,
    this.capitalization = TextCapitalization.none,
    this.maxResults,
  });

  @override
  ConsumerState<RrRecordSearchScreen> createState() => _RrRecordSearchScreenState();
}

class _RrRecordSearchScreenState extends ConsumerState<RrRecordSearchScreen> {
  final _ctrl = TextEditingController();
  Timer? _debounce;
  int _seq = 0;
  String _query = '';
  List<Map<String, dynamic>> _items = [];
  bool _loading = false;
  String? _error;

  @override
  void dispose() {
    _debounce?.cancel();
    _ctrl.dispose();
    super.dispose();
  }

  void _onChanged(String v) {
    _debounce?.cancel();
    _debounce = Timer(const Duration(milliseconds: 350), () => _run(v.trim()));
    setState(() {});
  }

  Future<void> _run(String q) async {
    final seq = ++_seq;
    if (q.length < widget.minChars) {
      setState(() { _query = q; _items = []; _loading = false; _error = null; });
      return;
    }
    setState(() { _query = q; _loading = true; _error = null; });
    try {
      final items = await runRrAction(context, ref, () => widget.search(ref, q));
      if (!mounted || seq != _seq) return;
      setState(() => _items = items);
    } catch (e) {
      if (!mounted || seq != _seq) return;
      setState(() { _items = []; _error = ref.read(apiServiceProvider).handleError(e); });
    } finally {
      if (mounted && seq == _seq) setState(() => _loading = false);
    }
  }

  Future<void> _add() async {
    final typed = _ctrl.text.trim();
    final created = await Navigator.of(context).push<Object?>(MaterialPageRoute(builder: (_) => widget.addScreen(typed)));
    if (!mounted) return;
    if (created != null && _query.length >= widget.minChars) _run(_query);   // show the new record if it matches
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return Scaffold(
      backgroundColor: Colors.white,
      appBar: AppBar(
        title: Text(widget.title, style: RrTone.title(size: 17, color: Colors.white)),
        backgroundColor: RrTone.blue,
        foregroundColor: Colors.white,
      ),
      floatingActionButton: FloatingActionButton.extended(
        onPressed: _add,
        backgroundColor: RrTone.orange,
        foregroundColor: Colors.white,
        icon: Icon(widget.addIcon),
        label: Text(widget.addLabel, style: RrTone.title(size: 14, color: Colors.white)),
      ),
      body: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Container(
            color: RrTone.paper,
            padding: const EdgeInsets.fromLTRB(16, 12, 16, 12),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              TextField(
                controller: _ctrl,
                autofocus: true,
                keyboardType: widget.keyboardType,
                textCapitalization: widget.capitalization,
                textInputAction: TextInputAction.search,
                onChanged: _onChanged,
                onSubmitted: (v) { _debounce?.cancel(); _run(v.trim()); },
                style: RrTone.body(size: 15, color: RrTone.ink),
                decoration: rrSearchDecoration(
                  hint: widget.hint,
                  clearTooltip: l10n.commonClose,
                  onClear: _ctrl.text.isEmpty ? null : () { _ctrl.clear(); _onChanged(''); },
                ),
              ),
            ]),
          ),
          if (_loading) const LinearProgressIndicator(minHeight: 2, color: RrTone.blue, backgroundColor: RrTone.paper),
          Expanded(child: _results(l10n)),
        ],
      ),
    );
  }

  Widget _results(AppLocalizations l10n) {
    if (_error != null) {
      return _message(l10n.rrRecordsSearchFailed(_error!), action: TextButton(onPressed: () => _run(_query), child: Text(l10n.commonRetry)));
    }
    if (_query.length < widget.minChars) {
      return _message(l10n.rrRecordsTypeMore(widget.minChars));
    }
    if (_items.isEmpty) {
      if (_loading) return const SizedBox.shrink();
      return _message(l10n.rrRecordsNoMatch(_query),
          action: OutlinedButton.icon(
            onPressed: _add,
            icon: Icon(widget.addIcon, color: RrTone.orange),
            label: Text(widget.addLabel, style: RrTone.title(size: 14, color: RrTone.orange)),
            style: OutlinedButton.styleFrom(side: const BorderSide(color: RrTone.orange)),
          ));
    }
    final full = widget.maxResults != null && _items.length >= widget.maxResults!;
    return ListView.separated(
      padding: const EdgeInsets.only(bottom: 96),                        // room above the Add button
      itemCount: _items.length + (full ? 1 : 0),
      separatorBuilder: (_, __) => const Divider(height: 1, thickness: 1, indent: 16, color: RrTone.hairline),
      itemBuilder: (context, i) {
        if (i == _items.length) {
          return Padding(
            padding: const EdgeInsets.fromLTRB(16, 14, 16, 0),
            child: Text(l10n.rrRecordsFirstResults(widget.maxResults!), style: RrTone.body(size: 12)),
          );
        }
        return widget.rowBuilder(context, _items[i]);
      },
    );
  }

  Widget _message(String text, {Widget? action}) => Padding(
        padding: const EdgeInsets.fromLTRB(24, 32, 24, 0),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(text, style: RrTone.body(size: 14)),
          if (action != null) ...[const SizedBox(height: 12), action],
        ]),
      );
}

/// A plain record row: [leading] (e.g. the plate), a bold first line and a quiet second line.
class RrRecordRow extends StatelessWidget {
  final Widget? leading;
  final String title;
  final String? subtitle;
  const RrRecordRow({super.key, this.leading, required this.title, this.subtitle});

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 14),
      child: Row(children: [
        if (leading != null) ...[leading!, const SizedBox(width: 14)],
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(title, style: RrTone.title(size: 14.5), maxLines: 2, overflow: TextOverflow.ellipsis),
            if (subtitle != null && subtitle!.isNotEmpty) ...[
              const SizedBox(height: 3),
              Text(subtitle!, style: RrTone.body(size: 12.5), maxLines: 2, overflow: TextOverflow.ellipsis),
            ],
          ]),
        ),
      ]),
    );
  }
}

/// The search box look shared by the RR records screens.
InputDecoration rrSearchDecoration({required String hint, VoidCallback? onClear, String? clearTooltip}) => InputDecoration(
      hintText: hint,
      hintStyle: RrTone.body(size: 15),
      prefixIcon: const Icon(Icons.search, color: RrTone.slate),
      suffixIcon: onClear == null
          ? null
          : IconButton(tooltip: clearTooltip, icon: const Icon(Icons.close, color: RrTone.slate), onPressed: onClear),
      filled: true,
      fillColor: Colors.white,
      contentPadding: const EdgeInsets.symmetric(vertical: 12),
      border: OutlineInputBorder(borderRadius: BorderRadius.circular(10), borderSide: const BorderSide(color: RrTone.hairline)),
      enabledBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(10), borderSide: const BorderSide(color: RrTone.hairline)),
      focusedBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(10), borderSide: const BorderSide(color: RrTone.blue, width: 1.6)),
    );

/// RR's verification value (Verified / Not Verified / Pending) as small coloured text with a dot. The value stays in
/// English like the trip and hire status badges (it is RR's stored value).
class RrVerificationText extends StatelessWidget {
  final String value;
  const RrVerificationText(this.value, {super.key});

  static Color colorOf(String v) => switch (v) {
        'Verified' => const Color(0xFF2E7D32),
        'Pending' => const Color(0xFFB26A00),
        _ => RrTone.slate,
      };

  @override
  Widget build(BuildContext context) {
    if (value.isEmpty) return const SizedBox.shrink();
    final c = colorOf(value);
    return Row(mainAxisSize: MainAxisSize.min, children: [
      Container(width: 7, height: 7, decoration: BoxDecoration(color: c, shape: BoxShape.circle)),
      const SizedBox(width: 5),
      Flexible(child: Text(value, overflow: TextOverflow.ellipsis, style: RrTone.body(size: 12, weight: FontWeight.w600, color: c))),
    ]);
  }
}


/// A photo thumbnail for the Edit sheets (user 2026-12-11: "cant see the picked photo, let the user preview it"): a photo
/// just picked on the phone ([path]) or one already in RR web ([rrFileId], fetched through /api/rr/file-preview). Tap opens
/// it full screen with zoom. A file that is not a picture (a PDF paper) shows a document icon.
class RrPhotoThumb extends ConsumerStatefulWidget {
  final String? path;
  final String? rrFileId;
  final double size;
  final VoidCallback? onRemove;
  const RrPhotoThumb({super.key, this.path, this.rrFileId, this.size = 64, this.onRemove});

  @override
  ConsumerState<RrPhotoThumb> createState() => _RrPhotoThumbState();
}

class _RrPhotoThumbState extends ConsumerState<RrPhotoThumb> {
  Uint8List? _bytes;
  bool _failed = false;

  @override
  void initState() {
    super.initState();
    _fetch();
  }

  @override
  void didUpdateWidget(RrPhotoThumb old) {
    super.didUpdateWidget(old);
    if (old.rrFileId != widget.rrFileId) _fetch();
  }

  Future<void> _fetch() async {
    final id = widget.rrFileId;
    if (widget.path != null || id == null || id.isEmpty) return;
    setState(() { _bytes = null; _failed = false; });
    try {
      final r = await ref.read(apiServiceProvider).dio.get('/api/rr/file-preview/$id', options: Options(responseType: ResponseType.bytes));
      if (mounted) setState(() => _bytes = Uint8List.fromList(r.data as List<int>));
    } catch (_) {
      if (mounted) setState(() => _failed = true);
    }
  }

  Widget _image(BoxFit fit) {
    Widget doc(_, __, ___) => const Center(child: Icon(Icons.description_outlined, color: RrTone.slate));
    if (widget.path != null) return Image.file(File(widget.path!), fit: fit, errorBuilder: doc);
    if (_bytes != null) return Image.memory(_bytes!, fit: fit, errorBuilder: doc);
    if (_failed) return const Center(child: Icon(Icons.broken_image_outlined, color: RrTone.slate));
    return const Center(child: SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2, color: RrTone.blue)));
  }

  void _open() => showDialog<void>(
        context: context,
        builder: (ctx) => Dialog.fullscreen(
          backgroundColor: Colors.black,
          child: Stack(children: [
            Positioned.fill(child: InteractiveViewer(maxScale: 5, child: _image(BoxFit.contain))),
            Positioned(
              top: 8,
              right: 8,
              child: SafeArea(
                child: IconButton(
                  tooltip: MaterialLocalizations.of(ctx).closeButtonTooltip,
                  onPressed: () => Navigator.pop(ctx),
                  icon: const Icon(Icons.close, color: Colors.white),
                ),
              ),
            ),
          ]),
        ),
      );

  @override
  Widget build(BuildContext context) => Stack(clipBehavior: Clip.none, children: [
        Semantics(
          button: true,
          label: AppLocalizations.of(context).rrPhotoOpen,
          child: InkWell(
            onTap: (widget.path != null || _bytes != null) ? _open : null,
            borderRadius: BorderRadius.circular(8),
            child: Container(
              width: widget.size,
              height: widget.size,
              clipBehavior: Clip.antiAlias,
              decoration: BoxDecoration(
                color: RrTone.paper,
                borderRadius: BorderRadius.circular(8),
                border: Border.all(color: RrTone.hairline),
              ),
              child: _image(BoxFit.cover),
            ),
          ),
        ),
        if (widget.onRemove != null)
          Positioned(
            top: -10,
            right: -10,
            child: IconButton(
              tooltip: AppLocalizations.of(context).commonDelete,
              visualDensity: VisualDensity.compact,
              onPressed: widget.onRemove,
              icon: const CircleAvatar(radius: 11, backgroundColor: RrTone.error, child: Icon(Icons.close, size: 14, color: Colors.white)),
            ),
          ),
      ]);
}
