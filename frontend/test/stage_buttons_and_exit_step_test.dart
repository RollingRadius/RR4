// RR trip stages screen, two problems found on the user's phone (2026-12-12):
// 1. the last button of every stage sat partly behind the phone's navigation bar;
// 2. Stage 4: after the exit checklist was saved, the next refresh of the trips list threw the user back from the
//    Diesel / Bilty step to the checklist;
// 3. a saved Stage 4 showed its 5 ticks empty: opening it saved a draft, and a draft hid the saved ticks;
// 4. only opening Stage 5 saved a draft too - a trip keeps ONE draft, so an unsent Stage 4 draft was lost.
import 'dart:convert';
import 'dart:io';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:fleet_management/core/theme/app_theme.dart';
import 'package:fleet_management/data/models/trip_model.dart';
import 'package:fleet_management/data/models/user_model.dart';
import 'package:fleet_management/data/services/api_service.dart';
import 'package:fleet_management/l10n/app_localizations.dart';
import 'package:fleet_management/presentation/screens/fleet_owner/rr_trip_stages_screen.dart';
import 'package:fleet_management/providers/auth_provider.dart';
import 'package:fleet_management/providers/location_tracking_provider.dart';
import 'package:fleet_management/providers/settings_provider.dart';
import 'package:fleet_management/providers/trip_provider.dart';

class _FakeAuth extends StateNotifier<AuthState> implements AuthNotifier {
  _FakeAuth(UserModel user) : super(AuthState(isInitialized: true, isAuthenticated: true, user: user, token: 't'));
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _FakeTracking extends StateNotifier<LocationTrackingState> implements LocationTrackingNotifier {
  _FakeTracking() : super(LocationTrackingState());
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

final _arbEn = jsonDecode(File('lib/l10n/app_en.arb').readAsStringSync()) as Map<String, dynamic>;
String _t(String key) => _arbEn[key] as String;

/// The fixture trip with only stages 1..[done] filled.
Map<String, dynamic> _tripAt(int done) {
  final raw = jsonDecode(File('test/fixtures/trip_rr41709.json').readAsStringSync()) as Map<String, dynamic>;
  final t = Map<String, dynamic>.from((raw['trip'] as Map<String, dynamic>?) ?? raw);
  for (final k in t.keys.toList()) {
    final m = RegExp(r'^(?:rr_)?s([1-5])_').firstMatch(k);
    if (m != null && int.parse(m.group(1)!) > done) t[k] = null;
  }
  return {...t, 'current_stage': done, 'status': 'ongoing', 'draft_data': null};
}

/// The app's real fonts (as trip_stages_ui_test.dart), so text is measured as on a phone.
Future<void> _loadRealFonts() async {
  ByteData bytes(String f) => ByteData.view(File('test/fixtures/fonts/$f.ttf').readAsBytesSync().buffer);
  const weights = [400, 500, 600, 700, 800];
  for (final fam in ['Manrope', 'Inter', 'Roboto']) {
    final all = FontLoader(fam);
    for (final w in weights) {
      all.addFont(Future.value(bytes('$fam-$w')));
      final one = FontLoader('${fam}_${w == 400 ? 'regular' : w}');
      one.addFont(Future.value(bytes('$fam-$w')));
      await one.load();
    }
    await all.load();
  }
  for (final (name, file) in [('Manrope_300', 'Manrope-400'), ('Manrope_900', 'Manrope-800'),
                              ('Inter_300', 'Inter-400'), ('Inter_900', 'Inter-800')]) {
    await (FontLoader(name)..addFont(Future.value(bytes(file)))).load();
  }
}

final ThemeData _appTheme = AppTheme.lightTheme.copyWith(
  textTheme: AppTheme.lightTheme.textTheme.apply(fontFamily: 'Roboto'),
  primaryTextTheme: AppTheme.lightTheme.primaryTextTheme.apply(fontFamily: 'Roboto'),
);

const _navBar = 48.0;

/// [server] answers every trip read; POST /stage/4 moves it to Stage 4, as our backend does.
Future<(List<String>, ProviderContainer)> _pump(WidgetTester tester, Map<String, dynamic> server,
    {int? initialStage}) async {
  tester.view.physicalSize = const Size(400, 900);
  tester.view.devicePixelRatio = 1.0;
  tester.view.padding = const FakeViewPadding(bottom: _navBar);
  tester.view.viewPadding = const FakeViewPadding(bottom: _navBar);
  addTearDown(tester.view.reset);
  SharedPreferences.setMockInitialValues({'app_locale': 'en'});
  final prefs = await SharedPreferences.getInstance();
  final user = UserModel.fromJson({
    'user_id': '11111111-1111-1111-1111-111111111111', 'username': 'test', 'role': 'logistic_partner',
    'role_key': 'logistic_partner', 'company_id': server['organization_id'], 'profile_completed': true,
    'status': 'active', 'auth_method': 'security_questions',
  });
  final calls = <String>[];
  final api = ApiService();
  api.dio.interceptors.insert(0, InterceptorsWrapper(onRequest: (o, h) {
    calls.add('${o.method} ${o.path}');
    Response ok(dynamic d) => Response(requestOptions: o, statusCode: 200, data: d);
    if (o.method == 'GET' && RegExp(r'/api/trips/[0-9a-f-]{36}$').hasMatch(o.path)) return h.resolve(ok({...server}));
    if (o.path.contains('/api/rr/refresh-trip/')) return h.resolve(ok({'changed': [], 'trip': server}));
    if (o.path.endsWith('/draft')) return h.resolve(ok({'success': true}));
    if (o.method == 'POST' && o.path.endsWith('/stage/4')) {
      final d = o.data as Map;
      server.addAll({
        'current_stage': 4, 'draft_data': null,
        for (final k in ['truck_moved', 'security_verified', 'bilty_checked', 'weight_checked', 'material_checked',
                         'vehicle_exit_datetime']) 's4_$k': d[k],
      });
      return h.resolve(ok({'success': true, 'trip': {...server}}));
    }
    return h.reject(DioException(requestOptions: o, type: DioExceptionType.badResponse,
        response: Response(requestOptions: o, statusCode: 404, data: {'detail': 'Not found'})));
  }));
  await tester.pumpWidget(ProviderScope(
    overrides: [
      sharedPreferencesProvider.overrideWithValue(prefs),
      authProvider.overrideWith((ref) => _FakeAuth(user)),
      locationTrackingProvider.overrideWith((ref) => _FakeTracking()),
      apiServiceProvider.overrideWithValue(api),
    ],
    child: MaterialApp(
      theme: _appTheme,
      locale: const Locale('en'),
      supportedLocales: const [Locale('en'), Locale('hi')],
      localizationsDelegates: const [
        AppLocalizations.delegate,
        GlobalMaterialLocalizations.delegate,
        GlobalWidgetsLocalizations.delegate,
        GlobalCupertinoLocalizations.delegate,
      ],
      home: RrTripStagesScreen(trip: TripModel.fromJson({...server}), initialStage: initialStage),
    ),
  ));
  await _settle(tester);
  return (calls, ProviderScope.containerOf(tester.element(find.byType(RrTripStagesScreen))));
}

Future<void> _settle(WidgetTester tester) async {
  for (var i = 0; i < 8; i++) {
    await tester.pump(const Duration(milliseconds: 250));
  }
}

Future<void> _close(WidgetTester tester) async {
  await tester.pumpWidget(const SizedBox());
  await tester.pump(const Duration(seconds: 70));
}

/// The stage's own (vertical, longest) scroll area, pulled to its very end.
Future<void> _scrollToEnd(WidgetTester tester) async {
  final positions = tester
      .stateList<ScrollableState>(find.byType(Scrollable))
      .where((s) => s.axisDirection == AxisDirection.down && s.position.hasContentDimensions)
      .map((s) => s.position)
      .toList()
    ..sort((a, b) => b.maxScrollExtent.compareTo(a.maxScrollExtent));
  positions.first.jumpTo(positions.first.maxScrollExtent);
  await tester.pump();
}

void main() {
  setUpAll(_loadRealFonts);

  group('the last button of a stage is above the navigation bar', () {
    // stages done -> the button at the bottom of what opens
    for (final (name, done, button) in [
      ('Stage 1', 0, 'stageCommonSaveContinue'),
      ('Stage 2', 1, 'stageS2IssueEntry'),
      ('Stage 3', 2, 'stageCommonCompleteStage'),
      ('Stage 4', 3, 'stageS4TruckExits'),
      ('Stage 5', 4, 'stageS5Complete'),
    ]) {
      testWidgets(name, (tester) async {
        await _pump(tester, _tripAt(done), initialStage: done);
        await _scrollToEnd(tester);
        final b = find.ancestor(of: find.text(_t(button)), matching: find.bySubtype<ElevatedButton>());
        expect(b, findsOneWidget);
        expect(tester.getRect(b).bottom, lessThanOrEqualTo(900 - _navBar));
        await _close(tester);
      });
    }
  });

  testWidgets('Stage 4: a list refresh after the checklist is saved keeps the Diesel / Bilty step and what was typed',
      (tester) async {
    final server = {..._tripAt(3), 's4_vehicle_exit_datetime': '2026-12-12T11:47:00+00:00'};
    final (calls, container) = await _pump(tester, server);
    await tester.tap(find.text(_t('stageS3NextStageExit')));
    await _settle(tester);

    for (final tile in ['stageS4TruckMoves', 'stageS4SecurityVerifies', 'stageDocEway', 'stageS4LoadedWeightSlip',
                        'stageS4MaterialDocs']) {
      await tester.ensureVisible(find.text(_t(tile)).last);
      await tester.pump();
      await tester.tap(find.text(_t(tile)).last);
      await tester.pump();
    }
    await _scrollToEnd(tester);
    await tester.tap(find.text(_t('stageS4TruckExits')));
    await _settle(tester);
    expect(calls.where((c) => c.startsWith('POST') && c.endsWith('/stage/4')), hasLength(1));
    final dieselStep = find.text(_t('stageS4ChecklistDone'));
    expect(dieselStep, findsOneWidget);

    final bilty = find.byType(TextField).last;
    await tester.ensureVisible(bilty);
    await tester.enterText(bilty, '4321');

    // what the dashboard's refresh does, 30 s later
    container.read(tripProvider.notifier).patchTrip(TripModel.fromJson({...server}));
    await _settle(tester);
    expect(dieselStep, findsOneWidget, reason: 'still on the Diesel / Bilty step');
    expect(find.text('4321'), findsOneWidget);

    // a list read that started before the save (still Stage 3) changes nothing either
    container.read(tripProvider.notifier).patchTrip(TripModel.fromJson({...server, 'current_stage': 3}));
    await _settle(tester);
    expect(dieselStep, findsOneWidget);
    await _close(tester);
  });

  // ------------------------------------------------------------------ the saved ticks
  Finder ticked() => find.descendant(of: find.byType(AnimatedContainer), matching: find.byIcon(Icons.check_rounded));
  bool canSave(WidgetTester tester) => tester.widget<ElevatedButton>(find.ancestor(
      of: find.text(_t('stageS4TruckExits')), matching: find.bySubtype<ElevatedButton>())).onPressed != null;
  final draft = {
    'stage': 4, 'saved_at': '2026-12-12T12:24:33+00:00',
    'data': {'bilty_number': '4821', 'vehicle_exit_datetime': '2026-12-12T12:23:00.000Z'},
  };
  bool isDraft(String c) => c.startsWith('PATCH') && c.endsWith('/draft');

  testWidgets('a saved Stage 4 shows its 5 ticks, also when a draft is there', (tester) async {
    await _pump(tester, {..._tripAt(4), 'draft_data': draft}, initialStage: 3);
    expect(ticked(), findsNWidgets(5));
    expect(canSave(tester), isTrue);
    await tester.tap(find.text(_t('stageS4DieselAndBilty')));
    await _settle(tester);
    expect(find.text('4821'), findsOneWidget, reason: 'the draft is still used for the rest');
    await _close(tester);
  });

  testWidgets('only opening a saved Stage 4 saves no draft; typing a bilty number does', (tester) async {
    final (calls, _) = await _pump(tester, {..._tripAt(4), 's4_bilty_synced': false}, initialStage: 3);
    expect(ticked(), findsNWidgets(5));
    await tester.pump(const Duration(seconds: 5));
    await _settle(tester);
    expect(calls.where(isDraft), isEmpty);
    await tester.tap(find.text(_t('stageS4DieselAndBilty')));
    await _settle(tester);
    expect(find.text('5204'), findsOneWidget, reason: 'the saved bilty number');
    await tester.enterText(find.text('5204'), '6301');
    await tester.pump(const Duration(seconds: 2));
    expect(calls.where(isDraft), hasLength(1));
    await _close(tester);
  });

  testWidgets('Stage 4 not saved yet: a draft does not tick anything', (tester) async {
    await _pump(tester, {..._tripAt(3), 'draft_data': draft}, initialStage: 3);
    expect(ticked(), findsNothing);
    expect(canSave(tester), isFalse);
    await _close(tester);
  });

  testWidgets('only opening Stage 5 saves no draft (the Stage 4 draft stays); changing the halting charge does',
      (tester) async {
    final (calls, _) = await _pump(tester, {..._tripAt(4), 's5_halting_charge': 500.0, 'draft_data': draft}, initialStage: 4);
    expect(find.text('500'), findsOneWidget, reason: 'the saved halting charge');
    await tester.pump(const Duration(seconds: 5));
    await _settle(tester);
    expect(calls.where(isDraft), isEmpty);
    await tester.enterText(find.text('500'), '650');
    await tester.pump(const Duration(seconds: 2));
    expect(calls.where(isDraft), hasLength(1));
    await _close(tester);
    expect(calls.where(isDraft), hasLength(1), reason: 'closing saves nothing more');
  });
}
