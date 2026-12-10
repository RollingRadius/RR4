import 'package:flutter/material.dart';
import 'package:fleet_management/l10n/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:fleet_management/presentation/screens/auth/login_screen.dart';
import 'package:fleet_management/presentation/screens/auth/signup_screen.dart';
import 'package:fleet_management/presentation/screens/auth/email_verification_screen.dart';
import 'package:fleet_management/presentation/screens/auth/code_verification_screen.dart';
import 'package:fleet_management/presentation/screens/auth/security_questions_screen.dart';
import 'package:fleet_management/presentation/screens/auth/password_recovery_screen.dart';
import 'package:fleet_management/presentation/screens/auth/username_recovery_screen.dart';
import 'package:fleet_management/presentation/screens/auth/profile_completion_screen.dart';
import 'package:fleet_management/presentation/screens/company/company_selection_screen.dart';
import 'package:fleet_management/presentation/screens/company/company_search_screen.dart';
import 'package:fleet_management/presentation/screens/company/company_create_screen.dart';
import 'package:fleet_management/presentation/screens/home/dashboard_screen.dart';
import 'package:fleet_management/presentation/screens/home/main_screen.dart';
import 'package:fleet_management/presentation/screens/fleet/fleet_hub_screen.dart';
import 'package:fleet_management/presentation/screens/vehicles/vehicles_list_screen.dart';
import 'package:fleet_management/presentation/screens/vehicles/add_vehicle_screen.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/rr_quick_add/add_rr_vehicle_screen.dart';
import 'package:fleet_management/presentation/screens/tracking/track_driver_search_screen.dart';
import 'package:fleet_management/presentation/screens/receiving_documents/receiving_documents_screen.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/rr_quick_add/add_rr_company_screen.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/rr_quick_add/add_rr_user_screen.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/rr_quick_add/vehicle_hire_requests_screen.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/rr_quick_add/add_market_vehicle_screen.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/rr_records/rr_companies_screen.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/rr_records/rr_drivers_screen.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/rr_records/rr_vehicles_screen.dart';
import 'package:fleet_management/presentation/screens/drivers/drivers_list_screen.dart';
import 'package:fleet_management/presentation/screens/drivers/driver_management_screen.dart';
import 'package:fleet_management/presentation/screens/drivers/driver_dashboard_screen.dart';
import 'package:fleet_management/presentation/screens/drivers/add_driver_screen.dart';
import 'package:fleet_management/presentation/screens/drivers/select_vehicle_screen.dart';
import 'package:fleet_management/presentation/screens/drivers/driver_onboarding_screen.dart';
import 'package:fleet_management/presentation/screens/drivers/assignment_confirmed_screen.dart';
import 'package:fleet_management/presentation/screens/drivers/onboarding_success_screen.dart';
import 'package:fleet_management/presentation/screens/organizations/organization_selector_screen.dart';
import 'package:fleet_management/presentation/screens/organizations/organization_management_screen.dart';
import 'package:fleet_management/presentation/screens/organizations/create_organization_screen.dart';
import 'package:fleet_management/presentation/screens/maintenance/maintenance_history_screen.dart';
import 'package:fleet_management/presentation/screens/maintenance/schedule_maintenance_screen.dart';
import 'package:fleet_management/presentation/screens/maintenance/digital_inspection_screen.dart';
import 'package:fleet_management/presentation/screens/trips/create_trip_screen.dart';
import 'package:fleet_management/presentation/screens/reports/reports_screen.dart';
import 'package:fleet_management/presentation/screens/reports/fuel_consumption_report_screen.dart';
import 'package:fleet_management/presentation/screens/roles/custom_roles_screen.dart';
import 'package:fleet_management/presentation/screens/roles/create_custom_role_screen.dart';
import 'package:fleet_management/presentation/screens/roles/edit_custom_role_screen.dart';
import 'package:fleet_management/presentation/screens/profile/profile_screen.dart';
import 'package:fleet_management/presentation/screens/profile/change_password_screen.dart';
import 'package:fleet_management/presentation/screens/settings/settings_screen.dart';
import 'package:fleet_management/presentation/screens/settings/branding_settings_screen.dart';
import 'package:fleet_management/presentation/screens/help/enhanced_help_screen.dart';
import 'package:fleet_management/presentation/screens/help/help_center_screen.dart';
import 'package:fleet_management/presentation/screens/tracking/live_tracking_screen.dart';
import 'package:fleet_management/presentation/screens/tracking/driver_history_screen.dart';
import 'package:fleet_management/presentation/screens/tracking/geofence_management_screen.dart';
import 'package:fleet_management/presentation/screens/tracking/geofence_alerts_screen.dart';
import 'package:fleet_management/presentation/screens/tracking/route_optimizer_screen.dart';
import 'package:fleet_management/presentation/screens/vehicles/vehicle_analytics_screen.dart';
import 'package:fleet_management/presentation/screens/driver/driver_home_screen.dart';
import 'package:fleet_management/presentation/screens/driver/driver_dashboard_screen.dart' show DriverHomeDashboardScreen;
import 'package:fleet_management/presentation/screens/load_owner/upload_load_requirement_screen.dart';
import 'package:fleet_management/presentation/screens/load_owner/load_owner_dashboard_screen.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/logistic_partner_dashboard.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/logistic_partner_worker_dashboard.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/lp_rr_ops_dashboard.dart';
import 'package:fleet_management/presentation/screens/load_receiver/load_receiver_dashboard.dart';
import 'package:fleet_management/presentation/screens/load_owner/load_owner_worker_dashboard.dart';
import 'package:fleet_management/presentation/screens/transporter/transporter_dashboard.dart';
import 'package:fleet_management/presentation/screens/worker_requests/worker_requests_screen.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/lp_workers_screen.dart';
import 'package:fleet_management/presentation/screens/load_owner/my_trips_screen.dart';
import 'package:fleet_management/presentation/screens/driver/driver_vehicle_screen.dart';
import 'package:fleet_management/presentation/screens/maintenance_supervisor/ms_work_orders_screen.dart';
import 'package:fleet_management/presentation/screens/maintenance_supervisor/ms_inventory_screen.dart';
import 'package:fleet_management/presentation/screens/maintenance_supervisor/ms_parts_request_screen.dart';
import 'package:fleet_management/presentation/screens/maintenance_supervisor/ms_review_onboarding_screen.dart';
import 'package:fleet_management/presentation/screens/maintenance_supervisor/ms_schedule_confirmed_screen.dart';
import 'package:fleet_management/presentation/screens/maintenance_supervisor/ms_maintenance_history_screen.dart';
import 'package:fleet_management/core/constants/app_constants.dart';
import 'package:fleet_management/core/routing/dashboard_route.dart';
import 'package:fleet_management/providers/auth_provider.dart';
import 'package:fleet_management/presentation/screens/splash/splash_screen.dart';

/// App Router Provider
final routerProvider = Provider<GoRouter>((ref) {
  /// Redirect non-logistic-partners away from logistic-partner-only routes.
  String? logisticPartnerOnly(BuildContext context, GoRouterState state) {
    final user = ref.read(authProvider).user;
    if (user == null) return AppConstants.routeLogin;
    if (user.isLogisticPartner) return null; // allow
    if (user.isLoadOwner) return AppConstants.routeLoadOwnerHome;
    return AppConstants.routeLogin;
  }

  // RR quick-add screens (Add Vehicle/Company/User) — usable by LP owners and
  // RR-ops workers, same roles allowed to hold an RR session per _RR_SESSION_ROLES.
  String? lpOrRrOpsOnly(BuildContext context, GoRouterState state) {
    final user = ref.read(authProvider).user;
    if (user == null) return AppConstants.routeLogin;
    if (user.isLogisticPartner || user.isLpRrOperations) return null; // allow
    if (user.isLoadOwner) return AppConstants.routeLoadOwnerHome;
    return AppConstants.routeLogin;
  }

  // Listen to auth state so router refreshes when user logs out
  final authNotifier = ValueNotifier<int>(0);
  ref.listen(authProvider, (_, __) => authNotifier.value++);

  return GoRouter(
    initialLocation: '/splash',
    debugLogDiagnostics: true,
    refreshListenable: authNotifier,
    redirect: (context, state) {
      final auth = ref.read(authProvider);
      if (!auth.isInitialized) return null;

      final isOnAuthPage = state.matchedLocation == AppConstants.routeLogin ||
          state.matchedLocation == AppConstants.routeSignup ||
          state.matchedLocation == '/splash' ||
          state.matchedLocation == '/security-questions' ||
          state.matchedLocation == '/company/selection' ||
          state.matchedLocation == '/company/search' ||
          state.matchedLocation == '/company/create' ||
          state.matchedLocation == '/verify-email' ||
          state.matchedLocation == '/verify-code' ||
          state.matchedLocation == '/password-recovery' ||
          state.matchedLocation == '/username-recovery';

      if (!auth.isAuthenticated && !isOnAuthPage) {
        return AppConstants.routeLogin;
      }

      final user = auth.user;

      // Global profile-completion gate — covers every entry path uniformly
      // (signup, login, or a silently-restored session on relaunch), not
      // just the ad hoc check that used to live only in login_screen.dart.
      // A profile-incomplete user must never reach a dashboard directly.
      // /splash is excluded for the same reason as the login/signup bounce
      // below — it owns its own navigation timing once auth state resolves,
      // so its minimum on-screen time isn't cut short by a redirect firing
      // the instant isInitialized flips true.
      if (auth.isAuthenticated && user != null && !user.profileCompleted &&
          state.matchedLocation != '/profile-complete' &&
          state.matchedLocation != '/splash') {
        return '/profile-complete';
      }

      // An authenticated user landing on /login or /signup (stale deep link,
      // back navigation, or a silently-restored session) belongs on their
      // own dashboard, not the login form.
      if (auth.isAuthenticated && user != null && user.profileCompleted &&
          (state.matchedLocation == AppConstants.routeLogin ||
              state.matchedLocation == AppConstants.routeSignup)) {
        return dashboardRouteFor(user);
      }

      // Prevent transporters from accessing LP/fleet-manager routes
      if (user != null && user.isTransporter) {
        final loc = state.matchedLocation;
        final isTransporterPage = loc.startsWith(AppConstants.routeTransporterHome) ||
            loc == AppConstants.routeLogin ||
            loc == '/profile-complete';
        if (!isTransporterPage) {
          return AppConstants.routeTransporterHome;
        }
      }

      return null;
    },
    routes: [
      // Splash Screen
      GoRoute(
        path: '/splash',
        name: 'splash',
        pageBuilder: (context, state) => const NoTransitionPage(
          child: SplashScreen(),
        ),
      ),

      // Authentication Routes
      GoRoute(
        path: AppConstants.routeLogin,
        name: 'login',
        pageBuilder: (context, state) => MaterialPage(
          key: state.pageKey,
          child: const LoginScreen(),
        ),
      ),
      GoRoute(
        path: AppConstants.routeSignup,
        name: 'signup',
        pageBuilder: (context, state) => MaterialPage(
          key: state.pageKey,
          child: const SignupScreen(),
        ),
      ),
      GoRoute(
        path: '/verify-email',
        name: 'verify-email',
        pageBuilder: (context, state) {
          final extra = state.extra as Map<String, dynamic>?;
          return MaterialPage(
            key: state.pageKey,
            child: EmailVerificationScreen(
              email: extra?['email'] as String?,
            ),
          );
        },
      ),
      GoRoute(
        path: '/verify-code',
        name: 'verify-code',
        pageBuilder: (context, state) {
          final extra = state.extra as Map<String, dynamic>?;
          return MaterialPage(
            key: state.pageKey,
            child: CodeVerificationScreen(
              verificationCode: extra?['verification_code'] as String?,
              email: extra?['email'] as String?,
              expiresAt: extra?['expires_at'] as DateTime?,
            ),
          );
        },
      ),
      GoRoute(
        path: '/security-questions',
        name: 'security-questions',
        pageBuilder: (context, state) {
          final extra = state.extra as Map<String, dynamic>?;
          return MaterialPage(
            key: state.pageKey,
            child: SecurityQuestionsScreen(
              signupData: extra,
            ),
          );
        },
      ),
      GoRoute(
        path: '/password-recovery',
        name: 'password-recovery',
        pageBuilder: (context, state) => MaterialPage(
          key: state.pageKey,
          child: const PasswordRecoveryScreen(),
        ),
      ),
      GoRoute(
        path: '/username-recovery',
        name: 'username-recovery',
        pageBuilder: (context, state) => MaterialPage(
          key: state.pageKey,
          child: const UsernameRecoveryScreen(),
        ),
      ),
      GoRoute(
        path: '/profile-complete',
        name: 'profile-complete',
        pageBuilder: (context, state) => MaterialPage(
          key: state.pageKey,
          child: const ProfileCompletionScreen(),
        ),
      ),

      // Company Routes
      GoRoute(
        path: '/company/selection',
        name: 'company-selection',
        pageBuilder: (context, state) {
          final extra = state.extra as Map<String, dynamic>?;
          return MaterialPage(
            key: state.pageKey,
            child: CompanySelectionScreen(
              signupData: extra,
            ),
          );
        },
      ),
      GoRoute(
        path: '/company/search',
        name: 'company-search',
        pageBuilder: (context, state) {
          final extra = state.extra as Map<String, dynamic>?;
          return MaterialPage(
            key: state.pageKey,
            child: CompanySearchScreen(
              signupData: extra,
            ),
          );
        },
      ),
      GoRoute(
        path: '/company/create',
        name: 'company-create',
        pageBuilder: (context, state) {
          final extra = state.extra as Map<String, dynamic>?;
          return MaterialPage(
            key: state.pageKey,
            child: CompanyCreateScreen(
              signupData: extra,
            ),
          );
        },
      ),

      // Logistic Partner Dashboard (standalone — has its own bottom nav)
      GoRoute(
        path: AppConstants.routeDashboard,
        name: 'fleet-manager-home',
        pageBuilder: (context, state) => const NoTransitionPage(
          child: LogisticPartnerDashboard(),
        ),
      ),

      // Available Loads for logistic partner (placeholder — full screen later)
      GoRoute(
        path: '/fleet-manager/available-loads',
        name: 'fleet-manager-available-loads',
        pageBuilder: (context, state) => const NoTransitionPage(
          child: LogisticPartnerDashboard(),
        ),
      ),

      // Logistic Partner Worker Dashboard
      GoRoute(
        path: AppConstants.routeLogisticPartnerWorkerHome,
        name: 'lp-worker-home',
        pageBuilder: (context, state) => const NoTransitionPage(
          child: LogisticPartnerWorkerDashboard(),
        ),
      ),

      // RR Operations Dashboard
      GoRoute(
        path: AppConstants.routeLpRrOperationsHome,
        name: 'lp-rr-ops-home',
        pageBuilder: (context, state) => const NoTransitionPage(
          child: LpRrOpsDashboard(),
        ),
      ),

      // Track — LP/RR-ops search a driver by phone and open a live,
      // driver-centric map, independent of any specific trip.
      GoRoute(
        path: '/track',
        name: 'track',
        redirect: (context, state) => lpOrRrOpsOnly(context, state),
        pageBuilder: (context, state) => MaterialPage(
          key: state.pageKey,
          child: const TrackDriverSearchScreen(),
        ),
      ),

      // Receiving Docs — LP/RR-ops upload one image (a physical receiving
      // sheet covering several trips) linked to every trip number it covers.
      GoRoute(
        path: '/receiving-documents',
        name: 'receiving-documents',
        redirect: (context, state) => lpOrRrOpsOnly(context, state),
        pageBuilder: (context, state) => MaterialPage(
          key: state.pageKey,
          child: const ReceivingDocumentsScreen(),
        ),
      ),

      // RR records (side menu, 2026-12-10): Vehicles / Companies / Drivers open to a search with the Add form inside;
      // Truck hire = /rr/vehicle-hire-requests (hire list + Hire Truck). The add routes below stay for direct links.
      GoRoute(
        path: '/rr/vehicles',
        name: 'rr-vehicles',
        redirect: (context, state) => lpOrRrOpsOnly(context, state),
        pageBuilder: (context, state) => MaterialPage(
          key: state.pageKey,
          child: const RrVehiclesScreen(),
        ),
      ),
      GoRoute(
        path: '/rr/companies',
        name: 'rr-companies',
        redirect: (context, state) => lpOrRrOpsOnly(context, state),
        pageBuilder: (context, state) => MaterialPage(
          key: state.pageKey,
          child: const RrCompaniesScreen(),
        ),
      ),
      GoRoute(
        path: '/rr/drivers',
        name: 'rr-drivers',
        redirect: (context, state) => lpOrRrOpsOnly(context, state),
        pageBuilder: (context, state) => MaterialPage(
          key: state.pageKey,
          child: const RrDriversScreen(),
        ),
      ),
      // RR quick-add sidebar shortcuts (LP + RR-ops) — write straight to RR,
      // no local RR4 database row, mirroring rr_kanpur's Add Vehicle/Company/User.
      GoRoute(
        path: '/rr/add-vehicle',
        name: 'rr-add-vehicle',
        redirect: (context, state) => lpOrRrOpsOnly(context, state),
        pageBuilder: (context, state) => MaterialPage(
          key: state.pageKey,
          child: const AddRrVehicleScreen(),
        ),
      ),
      GoRoute(
        path: '/rr/add-company',
        name: 'rr-add-company',
        redirect: (context, state) => lpOrRrOpsOnly(context, state),
        pageBuilder: (context, state) => MaterialPage(
          key: state.pageKey,
          child: const AddRrCompanyScreen(),
        ),
      ),
      GoRoute(
        path: '/rr/add-user',
        name: 'rr-add-user',
        redirect: (context, state) => lpOrRrOpsOnly(context, state),
        pageBuilder: (context, state) => MaterialPage(
          key: state.pageKey,
          child: const AddRrUserScreen(),
        ),
      ),
      GoRoute(
        path: '/rr/vehicle-hire-requests',
        name: 'rr-vehicle-hire-requests',
        redirect: (context, state) => lpOrRrOpsOnly(context, state),
        pageBuilder: (context, state) => MaterialPage(
          key: state.pageKey,
          child: const VehicleHireRequestsScreen(),
        ),
      ),
      GoRoute(
        path: '/rr/add-market-vehicle',
        name: 'rr-add-market-vehicle',
        redirect: (context, state) => lpOrRrOpsOnly(context, state),
        pageBuilder: (context, state) => MaterialPage(
          key: state.pageKey,
          child: const AddMarketVehicleScreen(),
        ),
      ),

      // Load Receiver Dashboard
      GoRoute(
        path: AppConstants.routeLoadReceiverHome,
        name: 'load-receiver-home',
        pageBuilder: (context, state) => const NoTransitionPage(
          child: LoadReceiverDashboard(),
        ),
      ),

      // Transporter Dashboard
      GoRoute(
        path: AppConstants.routeTransporterHome,
        name: 'transporter-home',
        pageBuilder: (context, state) => const NoTransitionPage(
          child: TransporterDashboard(),
        ),
      ),

      // Load Owner Worker Dashboard (Coming Soon)
      GoRoute(
        path: AppConstants.routeLoadOwnerWorkerHome,
        name: 'lo-worker-home',
        pageBuilder: (context, state) => const NoTransitionPage(
          child: LoadOwnerWorkerDashboard(),
        ),
      ),

      // Worker Requests Screen (accessible by LP and LO owners only)
      GoRoute(
        path: AppConstants.routeWorkerRequests,
        name: 'worker-requests',
        redirect: (context, state) {
          final user = ref.read(authProvider).user;
          if (user == null) return AppConstants.routeLogin;
          if (!user.isLogisticPartner && !user.isLoadOwner) {
            return AppConstants.routeDashboard;
          }
          return null;
        },
        pageBuilder: (context, state) => const MaterialPage(
          child: WorkerRequestsScreen(),
        ),
      ),

      // LP Workers Leaderboard Screen
      GoRoute(
        path: AppConstants.routeLpWorkers,
        name: 'lp-workers',
        pageBuilder: (context, state) => const MaterialPage(
          child: LpWorkersScreen(),
        ),
      ),

      // Load Owner Dashboard (standalone — has its own bottom nav)
      GoRoute(
        path: AppConstants.routeLoadOwnerHome,
        name: 'load-owner-home',
        pageBuilder: (context, state) => const NoTransitionPage(
          child: LoadOwnerDashboardScreen(),
        ),
      ),

      // Load Owner Upload (reached from the Loads tab in dashboard)
      GoRoute(
        path: AppConstants.routeLoadOwnerUpload,
        name: 'load-owner-upload',
        pageBuilder: (context, state) => MaterialPage(
          key: state.pageKey,
          child: const UploadLoadRequirementScreen(),
        ),
      ),

      // Load Owner My Trips
      GoRoute(
        path: AppConstants.routeLoadOwnerTrips,
        name: 'load-owner-trips',
        pageBuilder: (context, state) => MaterialPage(
          key: state.pageKey,
          child: const MyTripsScreen(),
        ),
      ),

      // Role-specific settings routes — now use the shared ProfileScreen
      // (was duplicated bespoke screens per role; consolidated so profile
      // fixes only need to happen in one place).
      GoRoute(
        path: '/load-owner/settings',
        name: 'load-owner-settings',
        pageBuilder: (context, state) => MaterialPage(
          key: state.pageKey,
          child: const ProfileScreen(),
        ),
      ),
      GoRoute(
        path: '/fleet-manager/settings',
        name: 'fleet-manager-settings',
        pageBuilder: (context, state) => MaterialPage(
          key: state.pageKey,
          child: const ProfileScreen(),
        ),
      ),

      // Shared routes — accessible by all roles (no fleet manager shell wrapping)
      GoRoute(
        path: '/profile',
        name: 'profile',
        pageBuilder: (context, state) => MaterialPage(
          key: state.pageKey,
          child: const ProfileScreen(),
        ),
      ),
      GoRoute(
        path: '/profile/change-password',
        name: 'change-password',
        pageBuilder: (context, state) => MaterialPage(
          key: state.pageKey,
          child: const ChangePasswordScreen(),
        ),
      ),
      GoRoute(
        path: '/settings',
        name: 'settings',
        pageBuilder: (context, state) => MaterialPage(
          key: state.pageKey,
          child: const SettingsScreen(),
        ),
      ),
      GoRoute(
        path: '/settings/branding',
        name: 'branding-settings',
        pageBuilder: (context, state) => MaterialPage(
          key: state.pageKey,
          child: const BrandingSettingsScreen(),
        ),
      ),
      GoRoute(
        path: '/help',
        name: 'help',
        pageBuilder: (context, state) => MaterialPage(
          key: state.pageKey,
          child: const HelpCenterScreen(),
        ),
      ),

      // Shell routes for fleet management sub-screens (vehicles, drivers, etc.)
      ShellRoute(
        builder: (context, state, child) => MainScreen(child: child),
        routes: [
          GoRoute(
            path: '/fleet-hub',
            name: 'fleet-hub',
            redirect: (context, state) =>
                logisticPartnerOnly(context, state),
            pageBuilder: (context, state) => const NoTransitionPage(
              child: FleetHubScreen(),
            ),
          ),
          // ── Vehicle routes (logistic_partner only) ───────────────────────
          GoRoute(
            path: '/vehicles',
            name: 'vehicles',
            redirect: (context, state) =>
                logisticPartnerOnly(context, state),
            pageBuilder: (context, state) => const NoTransitionPage(
              child: VehiclesListScreen(),
            ),
          ),
          GoRoute(
            path: '/vehicles/add',
            name: 'add-vehicle',
            redirect: (context, state) =>
                logisticPartnerOnly(context, state),
            pageBuilder: (context, state) => MaterialPage(
              key: state.pageKey,
              child: const AddVehicleScreen(),
            ),
          ),
          GoRoute(
            path: '/vehicles/:id',
            name: 'vehicle-details',
            redirect: (context, state) {
              final guard = logisticPartnerOnly(context, state);
              if (guard != null) return guard;
              final vehicleId = state.pathParameters['id']!;
              return '/vehicles/$vehicleId/analytics';
            },
          ),
          GoRoute(
            path: '/vehicles/:id/analytics',
            name: 'vehicle-analytics',
            redirect: (context, state) =>
                logisticPartnerOnly(context, state),
            pageBuilder: (context, state) {
              final vehicleId = state.pathParameters['id']!;
              final extra = state.extra as Map<String, dynamic>?;
              return MaterialPage(
                key: state.pageKey,
                child: VehicleAnalyticsScreen(
                  vehicleId: vehicleId,
                  vehicleName: extra?['vehicleName'] as String? ?? 'Vehicle',
                ),
              );
            },
          ),
          // ── Driver routes (logistic_partner only) ────────────────────────
          GoRoute(
            path: '/drivers',
            name: 'drivers',
            redirect: (context, state) =>
                logisticPartnerOnly(context, state),
            pageBuilder: (context, state) => const NoTransitionPage(
              child: DriverManagementScreen(),
            ),
          ),
          GoRoute(
            path: '/drivers/:id/view',
            name: 'driver-dashboard',
            redirect: (context, state) =>
                logisticPartnerOnly(context, state),
            pageBuilder: (context, state) {
              final driverId = state.pathParameters['id']!;
              return MaterialPage(
                key: state.pageKey,
                child: DriverDashboardScreen(driverId: driverId),
              );
            },
          ),
          GoRoute(
            path: '/drivers/add',
            name: 'add-driver',
            redirect: (context, state) =>
                logisticPartnerOnly(context, state),
            pageBuilder: (context, state) => MaterialPage(
              key: state.pageKey,
              child: const AddDriverScreen(),
            ),
          ),
          GoRoute(
            path: '/drivers/select-vehicle',
            name: 'select-vehicle',
            pageBuilder: (context, state) {
              final extra = state.extra as Map<String, dynamic>?;
              return MaterialPage(
                key: state.pageKey,
                child: SelectVehicleScreen(
                  driverName: extra?['driverName'] as String? ?? 'Driver',
                  driverId: extra?['driverId'] as String? ?? '',
                ),
              );
            },
          ),
          GoRoute(
            path: '/drivers/onboarding',
            name: 'driver-onboarding',
            pageBuilder: (context, state) => MaterialPage(
              key: state.pageKey,
              child: const DriverOnboardingScreen(),
            ),
          ),
          GoRoute(
            path: '/drivers/assignment-confirmed',
            name: 'assignment-confirmed',
            pageBuilder: (context, state) {
              final extra = state.extra as Map<String, dynamic>?;
              return MaterialPage(
                key: state.pageKey,
                child: AssignmentConfirmedScreen(
                  driverName: extra?['driverName'] as String? ?? 'Driver',
                  driverRole: extra?['driverRole'] as String? ?? '',
                  vehicleName: extra?['vehicleName'] as String? ?? 'Vehicle',
                  vehicleUnitId: extra?['vehicleUnitId'] as String? ?? '',
                ),
              );
            },
          ),
          GoRoute(
            path: '/drivers/onboarding-success',
            name: 'onboarding-success',
            pageBuilder: (context, state) {
              final extra = state.extra as Map<String, dynamic>?;
              return MaterialPage(
                key: state.pageKey,
                child: OnboardingSuccessScreen(
                  driverName: extra?['driverName'] as String? ?? 'Driver',
                  driverRole: extra?['driverRole'] as String? ?? '',
                  employeeId: extra?['employeeId'] as String? ?? '',
                ),
              );
            },
          ),
          GoRoute(
            path: '/organizations',
            name: 'organizations',
            pageBuilder: (context, state) => const NoTransitionPage(
              child: OrganizationSelectorScreen(),
            ),
          ),
          GoRoute(
            path: '/organizations/:id/manage',
            name: 'organization-management',
            pageBuilder: (context, state) {
              final id = state.pathParameters['id']!;
              final extra = state.extra as Map<String, dynamic>?;
              final name = extra?['name'] ?? 'Organization';
              return MaterialPage(
                key: state.pageKey,
                child: OrganizationManagementScreen(
                  organizationId: id,
                  organizationName: name,
                ),
              );
            },
          ),
          GoRoute(
            path: '/organizations/create',
            name: 'create-organization',
            pageBuilder: (context, state) => MaterialPage(
              key: state.pageKey,
              child: const CreateOrganizationScreen(),
            ),
          ),
          GoRoute(
            path: '/trips',
            name: 'trips',
            pageBuilder: (context, state) => NoTransitionPage(
              child: Scaffold(
                body: Center(
                  child: Column(
                    mainAxisAlignment: MainAxisAlignment.center,
                    children: [
                      Icon(Icons.route_outlined, size: 80, color: Colors.grey[300]),
                      const SizedBox(height: 16),
                      Text('Trips', style: TextStyle(fontSize: 24, color: Colors.grey[600])),
                      const SizedBox(height: 8),
                      Text('Coming soon...', style: TextStyle(color: Colors.grey[500])),
                    ],
                  ),
                ),
              ),
            ),
          ),
          // GPS Tracking Routes
          GoRoute(
            path: '/tracking/live',
            name: 'tracking-live',
            pageBuilder: (context, state) => const NoTransitionPage(
              child: LiveTrackingScreen(),
            ),
          ),
          GoRoute(
            path: '/tracking/history/:driverId',
            name: 'tracking-history',
            pageBuilder: (context, state) {
              final driverId = state.pathParameters['driverId']!;
              final extra = state.extra as Map<String, dynamic>?;
              final driverName = extra?['driverName'] ?? 'Driver';
              return MaterialPage(
                key: state.pageKey,
                child: DriverHistoryScreen(
                  driverId: driverId,
                  driverName: driverName,
                ),
              );
            },
          ),
          GoRoute(
            path: '/tracking/geofences',
            name: 'tracking-geofences',
            pageBuilder: (context, state) => MaterialPage(
              key: state.pageKey,
              child: const GeofenceManagementScreen(),
            ),
          ),
          GoRoute(
            path: '/tracking/geofence-alerts',
            name: 'geofence-alerts',
            pageBuilder: (context, state) => const NoTransitionPage(
              child: GeofenceAlertsScreen(),
            ),
          ),
          GoRoute(
            path: '/tracking/routes',
            name: 'tracking-routes',
            pageBuilder: (context, state) => MaterialPage(
              key: state.pageKey,
              child: const RouteOptimizerScreen(),
            ),
          ),
          GoRoute(
            path: '/maintenance/history/:vehicleId',
            name: 'maintenance-history',
            pageBuilder: (context, state) {
              final vehicleId = state.pathParameters['vehicleId']!;
              final extra = state.extra as Map<String, dynamic>?;
              final vehicleName = extra?['vehicleName'] ?? 'Vehicle';
              return MaterialPage(
                key: state.pageKey,
                child: MaintenanceHistoryScreen(
                  vehicleId: vehicleId,
                  vehicleName: vehicleName,
                ),
              );
            },
          ),
          GoRoute(
            path: '/maintenance/schedule',
            name: 'schedule-maintenance',
            pageBuilder: (context, state) {
              final extra = state.extra as Map<String, dynamic>?;
              return MaterialPage(
                key: state.pageKey,
                child: ScheduleMaintenanceScreen(
                  vehicleId: extra?['vehicleId'] as String?,
                  vehicleName: extra?['vehicleName'] as String?,
                ),
              );
            },
          ),
          GoRoute(
            path: '/maintenance/inspection/:vehicleId',
            name: 'digital-inspection',
            pageBuilder: (context, state) {
              final vehicleId = state.pathParameters['vehicleId']!;
              final extra = state.extra as Map<String, dynamic>?;
              final vehicleName = extra?['vehicleName'] ?? 'Vehicle';
              return MaterialPage(
                key: state.pageKey,
                child: DigitalInspectionScreen(
                  vehicleId: vehicleId,
                  vehicleName: vehicleName,
                ),
              );
            },
          ),
          GoRoute(
            path: '/trips/create',
            name: 'create-trip',
            pageBuilder: (context, state) => MaterialPage(
              key: state.pageKey,
              child: const CreateTripScreen(),
            ),
          ),
          GoRoute(
            path: '/reports',
            name: 'reports',
            pageBuilder: (context, state) => const NoTransitionPage(
              child: ReportsScreen(),
            ),
          ),
          GoRoute(
            path: '/reports/fuel',
            name: 'report-fuel',
            pageBuilder: (context, state) => MaterialPage(
              key: state.pageKey,
              child: const FuelConsumptionReportScreen(),
            ),
          ),
          GoRoute(
            path: '/roles/custom',
            name: 'custom-roles',
            pageBuilder: (context, state) => const NoTransitionPage(
              child: CustomRolesScreen(),
            ),
          ),
          GoRoute(
            path: '/roles/custom/create',
            name: 'create-custom-role',
            pageBuilder: (context, state) => MaterialPage(
              key: state.pageKey,
              child: const CreateCustomRoleScreen(),
            ),
          ),
          GoRoute(
            path: '/roles/custom/:id/edit',
            name: 'edit-custom-role',
            pageBuilder: (context, state) {
              final customRoleId = state.pathParameters['id']!;
              return MaterialPage(
                key: state.pageKey,
                child: EditCustomRoleScreen(customRoleId: customRoleId),
              );
            },
          ),

          // ── Maintenance Supervisor Routes ──────────────────────────────
          GoRoute(
            path: '/ms/work-orders',
            name: 'ms-work-orders',
            pageBuilder: (context, state) => const NoTransitionPage(
              child: MsWorkOrdersScreen(),
            ),
          ),
          GoRoute(
            path: '/ms/inventory',
            name: 'ms-inventory',
            pageBuilder: (context, state) => const NoTransitionPage(
              child: MsInventoryScreen(),
            ),
          ),
          GoRoute(
            path: '/ms/parts-request',
            name: 'ms-parts-request',
            pageBuilder: (context, state) => MaterialPage(
              key: state.pageKey,
              child: const MsPartsRequestScreen(),
            ),
          ),
          GoRoute(
            path: '/ms/review-onboarding',
            name: 'ms-review-onboarding',
            pageBuilder: (context, state) => MaterialPage(
              key: state.pageKey,
              child: const MsReviewOnboardingScreen(),
            ),
          ),
          GoRoute(
            path: '/ms/schedule-confirmed',
            name: 'ms-schedule-confirmed',
            pageBuilder: (context, state) {
              final extra = state.extra as Map<String, dynamic>?;
              return MaterialPage(
                key: state.pageKey,
                child: MsScheduleConfirmedScreen(
                  vehicleName: extra?['vehicleName'] as String?,
                  serviceType: extra?['serviceType'] as String?,
                  scheduledDate: extra?['scheduledDate'] as String?,
                ),
              );
            },
          ),
          GoRoute(
            path: '/ms/maintenance-history/:vehicleId',
            name: 'ms-maintenance-history',
            pageBuilder: (context, state) {
              final vehicleId = state.pathParameters['vehicleId']!;
              final extra = state.extra as Map<String, dynamic>?;
              return MaterialPage(
                key: state.pageKey,
                child: MsMaintenanceHistoryScreen(
                  vehicleId: vehicleId,
                  vehicleName: extra?['vehicleName'] as String? ?? vehicleId,
                  vehicleModel: extra?['vehicleModel'] as String? ?? 'Fleet Vehicle',
                ),
              );
            },
          ),

          // ── Driver Routes ──────────────────────────────────────────────
          GoRoute(
            path: '/driver/home',
            name: 'driver-home',
            pageBuilder: (context, state) => const NoTransitionPage(
              child: DriverHomeDashboardScreen(),
            ),
          ),
          GoRoute(
            path: '/driver/trips',
            name: 'driver-trips',
            pageBuilder: (context, state) => const NoTransitionPage(
              child: DriverHomeScreen(),
            ),
          ),
          GoRoute(
            path: '/driver/vehicle',
            name: 'driver-vehicle',
            pageBuilder: (context, state) => const NoTransitionPage(
              child: DriverVehicleScreen(),
            ),
          ),
        ],
      ),
    ],
    errorBuilder: (context, state) => Scaffold(
      appBar: AppBar(title: Text(AppLocalizations.of(context).appRouterErrorTitle)),
      body: Center(
        child: Text(AppLocalizations.of(context).appRouterPageNotFound(state.matchedLocation)),
      ),
    ),
  );
});
