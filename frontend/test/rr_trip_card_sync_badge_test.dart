// The sync badge on the RR trip card's "Trip Info" row says what is true for the trip (user 2026-12-12). It used to say
// "Synced to RR" on every trip, also under "Booking needs confirmation".
// - RR sync failed: RR refused the trip, or a stage (RR login needed counts too);
// - Not synced to RR: no trip in RR yet, or something saved here was not sent;
// - Synced to RR: the trip is in RR and everything saved here was sent.
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:fleet_management/data/models/trip_model.dart';
import 'package:fleet_management/data/models/user_model.dart';
import 'package:fleet_management/l10n/app_localizations.dart';
import 'package:fleet_management/presentation/widgets/rr_trip_card.dart';
import 'package:fleet_management/providers/auth_provider.dart';
import 'package:fleet_management/providers/location_tracking_provider.dart';
import 'package:fleet_management/providers/settings_provider.dart';

class _FakeAuth extends StateNotifier<AuthState> implements AuthNotifier {
  _FakeAuth() : super(AuthState(isInitialized: true, isAuthenticated: true, user: UserModel.fromJson({
          'user_id': 'u1', 'username': 'tester', 'role_key': 'logistic_partner', 'status': 'active'})));
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _FakeTracking extends StateNotifier<LocationTrackingState> implements LocationTrackingNotifier {
  _FakeTracking() : super(LocationTrackingState());
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

String _arb(String lang, String key) =>
    (jsonDecode(File('lib/l10n/app_$lang.arb').readAsStringSync()) as Map<String, dynamic>)[key] as String;

Future<void> _pump(WidgetTester tester, Map<String, dynamic> trip, {String lang = 'en', double width = 360, double scale = 1}) async {
  tester.view.physicalSize = Size(width, 2400);
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.reset);
  SharedPreferences.setMockInitialValues({'app_locale': lang});
  final prefs = await SharedPreferences.getInstance();
  await tester.pumpWidget(ProviderScope(
    overrides: [
      sharedPreferencesProvider.overrideWithValue(prefs),
      authProvider.overrideWith((ref) => _FakeAuth()),
      locationTrackingProvider.overrideWith((ref) => _FakeTracking()),
    ],
    child: MaterialApp(
      locale: Locale(lang),
      supportedLocales: const [Locale('en'), Locale('hi')],
      localizationsDelegates: const [
        AppLocalizations.delegate,
        GlobalMaterialLocalizations.delegate,
        GlobalWidgetsLocalizations.delegate,
        GlobalCupertinoLocalizations.delegate,
      ],
      builder: (context, child) => MediaQuery(
          data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(scale)), child: child!),
      home: Scaffold(body: SingleChildScrollView(child: RrTripCard(trip: TripModel.fromJson({
        'id': '11111111-1111-1111-1111-111111111111', 'trip_number': 'RR-57509', 'origin': 'Kanpur',
        'destination': 'Lucknow', 'load_item': 'Steel', 'status': 'ongoing', 'organization_id': 'o',
        'vehicle_number': 'UP32AB1234', 'created_at': '2026-12-12T12:00:00Z', ...trip,
      })))),
    ),
  ));
  await tester.pump(const Duration(milliseconds: 300));
}

const _inRr = {'rr_trip_id': '6b0045491386ba065e54cd7d', 'rr_trip_number': 'rlplwmz4185', 'rr_sync_status': 'trip_created'};
const _s = 'tripCardSyncedToRr', _n = 'stageRrNotSyncedTitle', _f = 'stageRrSyncFailedTitle';

void main() {
  for (final (name, trip, badge) in <(String, Map<String, dynamic>, String)>[
    ('RR refused the booking', {'rr_sync_status': 'failed', 'current_stage': 4}, _f),
    ('a stage RR did not take', {..._inRr, 'current_stage': 1, 'rr_s1_sync_status': 'failed'}, _f),
    ('a stage waiting for the RR login', {..._inRr, 'current_stage': 1, 'rr_s1_sync_status': 'auth_required'}, _f),
    ('a failed stage of a trip whose last stage is in RR',
        {..._inRr, 'current_stage': 5, 'rr_sync_status': 'pod_synced', 'rr_s3_sync_status': 'synced', 'rr_s1_sync_status': 'failed'}, _f),
    ('not in RR yet', {'rr_sync_status': 'not_synced', 'current_stage': 0}, _n),
    ('a stage saved and not sent', {..._inRr, 'current_stage': 1, 'rr_unsent': true}, _n),
    ('Stage 3 done and never sent (saved before the "unsent" mark existed)', {..._inRr, 'current_stage': 4}, _n),
    ('all stages done, Stage 5 not sent', {..._inRr, 'current_stage': 5, 'rr_sync_status': 'bilty_synced', 'rr_s3_sync_status': 'synced'}, _n),
    ('a new trip in RR', {..._inRr, 'current_stage': 0}, _s),
    ('Stage 2 without a loading slip (nothing to send)',
        {..._inRr, 'current_stage': 2, 'rr_s1_sync_status': 'synced', 'rr_s2_sync_status': 'not_synced'}, _s),
    ('everything sent', {..._inRr, 'current_stage': 5, 'rr_sync_status': 'pod_synced', 'rr_s3_sync_status': 'synced'}, _s),
  ]) {
    testWidgets('$name -> "${_arb('en', badge)}"', (tester) async {
      await _pump(tester, trip);
      for (final k in [_s, _n, _f]) {
        expect(find.text(_arb('en', k)), k == badge ? findsOneWidget : findsNothing, reason: k);
      }
    });
  }

  for (final lang in ['en', 'hi']) {
    for (final (trip, badge) in <(Map<String, dynamic>, String)>[
      ({..._inRr, 'rr_s1_sync_status': 'failed'}, _f), ({}, _n), (_inRr, _s),
    ]) {
      testWidgets('$lang "$badge" fits a 320 px phone at 130% text', (tester) async {
        await _pump(tester, trip, lang: lang, width: 320, scale: 1.3);
        expect(find.text(_arb(lang, badge)), findsOneWidget);
        expect(tester.takeException(), isNull);
      });
    }
  }

  testWidgets('badge and arrow sit at the right edge of the card', (tester) async {
    await _pump(tester, {..._inRr, 'current_stage': 0});
    final card = tester.getRect(find.byType(RrTripCard)).right;
    final arrow = tester.getRect(find.byIcon(Icons.keyboard_arrow_down_rounded)).right;
    expect(card - arrow, lessThanOrEqualTo(32));
    expect(tester.getRect(find.byIcon(Icons.keyboard_arrow_down_rounded)).left
        - tester.getRect(find.text(_arb('en', _s))).right, lessThanOrEqualTo(16));
  });
}
