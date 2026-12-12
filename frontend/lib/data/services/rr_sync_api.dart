import 'dart:convert';

import 'package:dio/dio.dart';
import 'package:fleet_management/data/services/api_service.dart';

// ─── Login result ─────────────────────────────────────────────────────────────

class RrLoginResult {
  final String token;
  final String rrUserId;
  const RrLoginResult({required this.token, required this.rrUserId});
}

// ─── API client ───────────────────────────────────────────────────────────────

/// RR Sync API — proxy calls to /api/rr/*
class RrSyncApi {
  final ApiService _apiService;
  RrSyncApi(this._apiService);

  Dio get dio => _apiService.dio;

  /// GET /api/rr/sync/ready
  /// Returns {ready: [...], missing_data: [...], ready_count: int}
  Future<Map<String, dynamic>> getReadyTrips() async {
    final resp = await _apiService.dio.get('/api/rr/sync/ready');
    return Map<String, dynamic>.from(resp.data);
  }

  /// POST /api/rr/auth/login
  /// Body: {username, password} → returns {token, rr_user_id}
  Future<RrLoginResult> loginToRr(String username, String password) async {
    final resp = await _apiService.dio.post(
      '/api/rr/auth/login',
      data: {'username': username, 'password': password},
    );
    final data = resp.data as Map<String, dynamic>;
    final token = data['token'] as String?;
    if (token == null || token.isEmpty) throw Exception('No token received');
    final rrUserId = data['rr_user_id'] as String? ?? '';
    return RrLoginResult(token: token, rrUserId: rrUserId);
  }

  /// GET /api/rr/connection-status
  /// Returns {connected: bool, expires_at: String?, expiring_soon: bool}
  Future<Map<String, dynamic>> getConnectionStatus() async {
    final resp = await _apiService.dio.get('/api/rr/connection-status');
    return Map<String, dynamic>.from(resp.data);
  }

  /// POST /api/rr/disconnect — LP/RR-ops only, the "Disconnect" button.
  Future<void> disconnectRr() async {
    await _apiService.dio.post('/api/rr/disconnect');
  }

  /// POST /api/rr/sync/trip/{trip_id}
  /// Body: {rr_token} — [rrToken] is optional, falls back to the org's RR session.
  Future<Map<String, dynamic>> triggerTripSync(String tripId, [String? rrToken]) async {
    final resp = await _apiService.dio.post(
      '/api/rr/sync/trip/$tripId',
      data: {if (rrToken != null) 'rr_token': rrToken},
    );
    return Map<String, dynamic>.from(resp.data);
  }

  /// GET /api/rr/sync/status/{trip_id}
  Future<Map<String, dynamic>> getSyncStatus(String tripId) async {
    final resp = await _apiService.dio.get('/api/rr/sync/status/$tripId');
    return Map<String, dynamic>.from(resp.data);
  }

  /// POST /api/rr/complete-trip/{trip_id}
  /// Body: {rr_token} — calls POST /create_trip on RR web, saves rr_trip_id + rr_parcel_id
  Future<Map<String, dynamic>> completeTripInRr(String tripId, String rrToken) async {
    final resp = await _apiService.dio.post(
      '/api/rr/complete-trip/$tripId',
      data: {'rr_token': rrToken},
    );
    return Map<String, dynamic>.from(resp.data);
  }

  /// POST /api/rr/reassign-driver/{trip_id}
  /// Body: {rr_token, driver_rr_id} — calls RR's add_vehicle_crew to change
  /// who's assigned as the trip's driver (My Trips column + crew dialog),
  /// LP/RR-ops only. Independent of doc sync — call after uploading the new
  /// driver's docs/numbers if those need pushing too.
  /// [rrToken] is optional — the backend falls back to the org's own
  /// auto-refreshing RR session when omitted, only requiring a fresh
  /// interactive login (409) if the org genuinely has no valid session.
  Future<Map<String, dynamic>> reassignDriver({
    required String tripId,
    String? rrToken,
    required String driverRrId,
    // The user was warned this driver has another open trip and chose to reassign:
    // the server unlinks him from that trip and tracks him on this one.
    bool moveFromOpenTrip = false,
  }) async {
    final resp = await _apiService.dio.post(
      '/api/rr/reassign-driver/$tripId',
      data: {
        if (rrToken != null) 'rr_token': rrToken,
        'driver_rr_id': driverRrId,
        if (moveFromOpenTrip) 'move_from_open_trip': true,
      },
    );
    return Map<String, dynamic>.from(resp.data);
  }

  /// GET /api/rr/prefill?driver_rr_id=&vehicle_rr_id= — pulls whatever RR
  /// already has for a previously-hired driver/vehicle (name/phone/DL+Aadhaar
  /// number+photos for the driver; RC(front+back)/PUC/Fitness/Permit
  /// number+photos, insurance, and crew for the vehicle) so Stage 1 doesn't
  /// need re-entry. Pass either or both ids. Photo values are RR file ids,
  /// not URLs — resolve via [filePreviewUrl] / the file-preview proxy.
  Future<Map<String, dynamic>> getPrefill({String? driverRrId, String? vehicleRrId}) async {
    final resp = await _apiService.dio.get(
      '/api/rr/prefill',
      queryParameters: {
        if (driverRrId != null) 'driver_rr_id': driverRrId,
        if (vehicleRrId != null) 'vehicle_rr_id': vehicleRrId,
      },
    );
    return Map<String, dynamic>.from(resp.data);
  }

  // ─── Quick-add: Vehicle / Company / User directly on RR ──────────────────────

  /// GET /api/rr/users/search?q=&rr_token= — typeahead by phone prefix or name.
  /// [driversOnly] restricts results to driver-role users (plus untagged
  /// legacy users) — only the trip Driver picker should pass true; other
  /// callers (vehicle owner / company contact / hire-person search) must
  /// leave it false so non-driver users aren't excluded.
  Future<List<Map<String, dynamic>>> searchRrUsers(
    String q, {
    String? rrToken,
    bool driversOnly = false,
  }) async {
    if (q.isEmpty) return [];
    final resp = await _apiService.dio.get(
      '/api/rr/users/search',
      queryParameters: {'q': q, if (rrToken != null) 'rr_token': rrToken, 'drivers_only': driversOnly},
    );
    final items = (resp.data as Map<String, dynamic>)['items'] as List? ?? [];
    return items.cast<Map<String, dynamic>>();
  }

  /// GET /api/rr/companies/search?q=&rr_token= — typeahead by company name
  Future<List<Map<String, dynamic>>> searchRrCompanies(String q, [String? rrToken]) async {
    if (q.isEmpty) return [];
    final resp = await _apiService.dio.get(
      '/api/rr/companies/search',
      queryParameters: {'q': q, if (rrToken != null) 'rr_token': rrToken},
    );
    final items = (resp.data as Map<String, dynamic>)['items'] as List? ?? [];
    return items.cast<Map<String, dynamic>>();
  }

  /// GET /api/rr/vehicle-engine-models/search?q=&rr_token= — typeahead by engine model name
  Future<List<Map<String, dynamic>>> searchVehicleEngineModels(String q, [String? rrToken]) async {
    if (q.isEmpty) return [];
    final resp = await _apiService.dio.get(
      '/api/rr/vehicle-engine-models/search',
      queryParameters: {'q': q, if (rrToken != null) 'rr_token': rrToken},
    );
    final items = (resp.data as Map<String, dynamic>)['items'] as List? ?? [];
    return items.cast<Map<String, dynamic>>();
  }

  /// POST /api/rr/vehicles — creates a new vehicle directly on RR
  Future<Map<String, dynamic>> createRrVehicle({
    String? rrToken,
    required String engineModelId,
    required String rcNumber,
    required String ownerUserId,
    String? companyId,
    // RR web's Add Vehicle body fields + travel locations (user, 2026-11-28)
    String? bodyType,
    int? numberOfWheels,
    double? carryingCapacity,
    String? capacityUnit,
    String? axleType,
    double? bodyLengthInFeet,
    double? bodyHeightInFeet,
    List<Map<String, dynamic>> travelLocations = const [],
  }) async {
    final resp = await _apiService.dio.post(
      '/api/rr/vehicles',
      data: {
        if (rrToken != null) 'rr_token': rrToken,
        'engine_model_id': engineModelId,
        'rc_number': rcNumber,
        'owner_user_id': ownerUserId,
        'company_id': companyId,
        'body_type': bodyType,
        'number_of_wheels': numberOfWheels,
        'carrying_capacity': carryingCapacity,
        'capacity_unit': capacityUnit,
        'axle_type': axleType,
        'body_length_in_feet': bodyLengthInFeet,
        'body_height_in_feet': bodyHeightInFeet,
        'travel_locations': travelLocations,
      },
    );
    return Map<String, dynamic>.from(resp.data);
  }

  /// POST /api/rr/vehicles/assign-driver — attaches a driver to a vehicle's RR
  /// crew. RR's own booking confirmation reads the driver off the vehicle's
  /// crew field, not off any driver id passed alongside a trip — required
  /// before RR will let a driverless vehicle be booked.
  Future<Map<String, dynamic>> assignVehicleDriver({
    String? rrToken,
    required String vehicleId,
    required String driverUserId,
  }) async {
    final resp = await _apiService.dio.post(
      '/api/rr/vehicles/assign-driver',
      data: {
        if (rrToken != null) 'rr_token': rrToken,
        'vehicle_id': vehicleId,
        'driver_user_id': driverUserId,
      },
    );
    return Map<String, dynamic>.from(resp.data);
  }

  /// GET /api/rr/records/companies — RR web's Companies list: newest first, 10 a page; `q` = start of the name / business
  /// type / company function, or part of the owner's phone (RR's own get_all_companies search).
  Future<Map<String, dynamic>> listRrCompanies({String q = '', int page = 1, int perPage = 10}) async {
    final resp = await _apiService.dio.get('/api/rr/records/companies', queryParameters: {
      if (q.isNotEmpty) 'q': q,
      'page': page,
      'per_page': perPage,
    });
    return Map<String, dynamic>.from(resp.data as Map);
  }

  /// DELETE /api/rr/records/companies/{id}?etag= — RR web's company Delete (soft delete in RR web; CSR or primary owner).
  Future<void> deleteRrCompany(String companyId, String etag) async {
    await _apiService.dio.delete('/api/rr/records/companies/$companyId', queryParameters: {'etag': etag});
  }

  // ── Vehicle Edit (RR web's Edit Vehicle, section by section). Each save answers with the vehicle reloaded. ──
  String _veh(String id) => '/api/rr/records/vehicles/$id';

  Future<Map<String, dynamic>> editRrVehicleVerification(String vehicleId, String verification) async =>
      _map(await _apiService.dio.patch('${_veh(vehicleId)}/verification', data: {'verification': verification}));

  Future<Map<String, dynamic>> editRrVehicleEngine(String vehicleId, {required String modelId, required String engineNumber, int? makeYear}) async =>
      _map(await _apiService.dio.patch('${_veh(vehicleId)}/engine',
          data: {'model_id': modelId, 'engine_number': engineNumber, 'make_year': makeYear}));

  /// [body]: body_type, number_of_wheels, axle_type, carrying_capacity, capacity_unit, body_length_in_feet, body_height_in_feet.
  Future<Map<String, dynamic>> editRrVehicleBody(String vehicleId, Map<String, dynamic> body) async =>
      _map(await _apiService.dio.patch('${_veh(vehicleId)}/body', data: body));

  /// The whole list: [{location_type, location_purpose, city_id | state_id}].
  Future<Map<String, dynamic>> editRrVehicleTravel(String vehicleId, List<Map<String, dynamic>> rows) async =>
      _map(await _apiService.dio.put('${_veh(vehicleId)}/travel-locations', data: {'rows': rows}));

  /// The whole list: [{worker_id, position: Driver | Helper}].
  Future<Map<String, dynamic>> editRrVehicleCrew(String vehicleId, List<Map<String, dynamic>> rows) async =>
      _map(await _apiService.dio.put('${_veh(vehicleId)}/crew', data: {'rows': rows}));

  /// Photos kept (their RR ids) + new photos; up to 6 in all.
  Future<Map<String, dynamic>> editRrVehicleGallery(String vehicleId, List<String> keepIds, List<String> newPaths) async =>
      _map(await _apiService.dio.post('${_veh(vehicleId)}/gallery', data: FormData.fromMap({
        'keep_ids': jsonEncode(keepIds),
        'files': [for (final p in newPaths) await MultipartFile.fromFile(p)],
      })));

  /// Add ([index] null, needs [frontPath]) or edit one paper; a side not re-picked keeps its photo via the keep id.
  Future<Map<String, dynamic>> saveRrVehiclePaper(String vehicleId, {required String idName, required String number, int? index,
      String? frontKeepId, String? backKeepId, String? frontPath, String? backPath}) async =>
      _map(await _apiService.dio.post('${_veh(vehicleId)}/papers', data: FormData.fromMap({
        'id_name': idName, 'number': number,
        if (index != null) 'index': index,
        if (frontKeepId != null) 'front_keep_id': frontKeepId,
        if (backKeepId != null) 'back_keep_id': backKeepId,
        if (frontPath != null) 'front': await MultipartFile.fromFile(frontPath),
        if (backPath != null) 'back': await MultipartFile.fromFile(backPath),
      })));

  /// [expiryDate] as YYYY-MM-DD; new files replace the old ones, none keeps them.
  Future<Map<String, dynamic>> saveRrVehicleInsurance(String vehicleId, {required String policyNumber, required String insuredByCompanyId,
      required String expiryDate, required double declaredValue, required String currency, List<String> filePaths = const []}) async =>
      _map(await _apiService.dio.post('${_veh(vehicleId)}/insurance', data: FormData.fromMap({
        'policy_number': policyNumber, 'insured_by_company_id': insuredByCompanyId, 'expiry_date': expiryDate,
        'main_declared_value': declaredValue, 'currency': currency,
        'files': [for (final p in filePaths) await MultipartFile.fromFile(p)],
      })));

  // ── Company Edit (RR web's view-company page). Every save answers with the company reloaded (as RR web's page does). ──
  Map<String, dynamic> _map(Response r) => Map<String, dynamic>.from(r.data as Map);
  String _co(String id) => '/api/rr/records/companies/$id';

  /// GET /api/rr/records/companies/{id} — every card of RR web's Edit company page.
  Future<Map<String, dynamic>> getRrCompany(String companyId) async => _map(await _apiService.dio.get(_co(companyId)));

  Future<Map<String, dynamic>> editRrCompanyDetails(String companyId, Map<String, dynamic> body) async =>
      _map(await _apiService.dio.patch('${_co(companyId)}/details', data: body));

  Future<Map<String, dynamic>> uploadRrCompanyLogo(String companyId, String etag, String filePath) async =>
      _map(await _apiService.dio.post('${_co(companyId)}/logo',
          data: FormData.fromMap({'etag': etag, 'file': await MultipartFile.fromFile(filePath)})));

  /// Add or edit one paper; a new paper needs [frontPath]. [removeBack] clears the back photo (RR web: {"photo": null}).
  Future<Map<String, dynamic>> saveRrCompanyPaper(String companyId, {required String etag, required String idName,
      required String number, String holder = '', String? frontPath, String? backPath, bool removeBack = false}) async {
    final form = FormData.fromMap({
      'etag': etag, 'id_name': idName, 'number': number, 'id_holder_name': holder, 'remove_back': removeBack,
      if (frontPath != null) 'front': await MultipartFile.fromFile(frontPath),
      if (backPath != null) 'back': await MultipartFile.fromFile(backPath),
    });
    return _map(await _apiService.dio.post('${_co(companyId)}/papers', data: form));
  }

  Future<Map<String, dynamic>> deleteRrCompanyPaper(String companyId, String idName, String etag) async => _map(
      await _apiService.dio.delete('${_co(companyId)}/papers/${Uri.encodeComponent(idName)}', queryParameters: {'etag': etag}));

  /// [body]: location_purpose, location_type (City / State), city_id or state_id, address_line_1, pin (+ etag to edit).
  Future<Map<String, dynamic>> addRrCompanyPlace(String companyId, Map<String, dynamic> body) async =>
      _map(await _apiService.dio.post('${_co(companyId)}/places', data: body));

  Future<Map<String, dynamic>> editRrCompanyPlace(String companyId, String locationId, Map<String, dynamic> body) async =>
      _map(await _apiService.dio.patch('${_co(companyId)}/places/$locationId', data: body));

  Future<Map<String, dynamic>> deleteRrCompanyPlace(String companyId, String locationId, String etag) async =>
      _map(await _apiService.dio.delete('${_co(companyId)}/places/$locationId', queryParameters: {'etag': etag}));

  /// RR web's person lookup for a worker: exact phone, else exact username.
  Future<List<Map<String, dynamic>>> lookupRrPerson(String q) async {
    final r = await _apiService.dio.get('/api/rr/records/people/lookup', queryParameters: {'q': q});
    return ((r.data as Map?)?['items'] as List? ?? []).cast<Map<String, dynamic>>();
  }

  Future<Map<String, dynamic>> addRrCompanyWorker(String companyId, String locationId, String phoneOrUsername, String position) async =>
      _map(await _apiService.dio.post('${_co(companyId)}/places/$locationId/workers',
          data: {'phone_or_username': phoneOrUsername, 'position': position}));

  Future<Map<String, dynamic>> editRrCompanyWorker(String companyId, String workerRecordId,
          {required String etag, required String workerUserId, required String position}) async =>
      _map(await _apiService.dio.patch('${_co(companyId)}/workers/$workerRecordId',
          data: {'etag': etag, 'worker_user_id': workerUserId, 'position': position}));

  Future<Map<String, dynamic>> deleteRrCompanyWorker(String companyId, String workerRecordId, String etag) async =>
      _map(await _apiService.dio.delete('${_co(companyId)}/workers/$workerRecordId', queryParameters: {'etag': etag}));

  /// The whole list, as RR web sends it: [{number (10 digits), for}].
  Future<Map<String, dynamic>> saveRrCompanyPhones(String companyId, String etag, List<Map<String, String>> rows) async =>
      _map(await _apiService.dio.put('${_co(companyId)}/phone-numbers', data: {'etag': etag, 'rows': rows}));

  Future<Map<String, dynamic>> saveRrCompanyBookCounter(String companyId, String etag,
          {String? bilty, String? challan, String? invoice}) async =>   // null = not changed, '' = cleared
      _map(await _apiService.dio.patch('${_co(companyId)}/book-counter', data: {
        'etag': etag,
        if (bilty != null) 'bilty': bilty,
        if (challan != null) 'challan': challan,
        if (invoice != null) 'invoice': invoice,
      }));

  Future<Map<String, dynamic>> saveRrCompanySurge(String companyId, String etag, double? rate) async =>
      _map(await _apiService.dio.patch('${_co(companyId)}/surge-charge', data: {'etag': etag, 'surge_charge_rate': rate}));

  /// DELETE /api/rr/records/vehicles/{id} — RR web's vehicle Delete; RR refuses it ("Vehicles can not be deleted", 422 here).
  Future<void> deleteRrVehicle(String vehicleId) async {
    await _apiService.dio.delete('/api/rr/records/vehicles/$vehicleId');
  }

  /// GET /api/rr/companies/name-check?name= — RR web's Add company check: is a company with this name (any case) in RR?
  /// Returns {available: bool, existing: {company_id, name, source} | null}.
  Future<Map<String, dynamic>> checkRrCompanyName(String name) async {
    final resp = await _apiService.dio.get('/api/rr/companies/name-check', queryParameters: {'name': name});
    return Map<String, dynamic>.from(resp.data as Map);
  }

  /// POST /api/rr/companies — creates a new company (vehicle provider) directly on RR
  Future<Map<String, dynamic>> createRrCompany({
    String? rrToken,
    required String name,
    required String cityId,
    required String businessType,
    String? ownerUserId,
    String? newOwnerPhone,
  }) async {
    final resp = await _apiService.dio.post(
      '/api/rr/companies',
      data: {
        if (rrToken != null) 'rr_token': rrToken,
        'name': name,
        'city_id': cityId,
        'business_type': businessType,
        'owner_user_id': ownerUserId,
        'new_owner_phone': newOwnerPhone,
      },
    );
    return Map<String, dynamic>.from(resp.data);
  }

  /// POST /api/rr/users — creates a new user (driver) directly on RR
  Future<Map<String, dynamic>> createRrUser({
    String? rrToken,
    required String name,
    required String phone,
  }) async {
    final resp = await _apiService.dio.post(
      '/api/rr/users',
      data: {if (rrToken != null) 'rr_token': rrToken, 'name': name, 'phone': phone},
    );
    return Map<String, dynamic>.from(resp.data);
  }

  // ─── Vehicle hire requests ────────────────────────────────────────────────────

  /// GET /api/rr/vehicle-hire-requests — pending hire requests for vehicles
  /// your company owns
  Future<List<Map<String, dynamic>>> getVehicleHireRequests({String status = 'All', String? rrToken}) async {
    final resp = await _apiService.dio.get(
      '/api/rr/vehicle-hire-requests',
      queryParameters: {'status': status, if (rrToken != null) 'rr_token': rrToken},
    );
    final items = (resp.data as Map<String, dynamic>)['items'] as List? ?? [];
    return items.cast<Map<String, dynamic>>();
  }

  /// POST /api/rr/vehicle-hire-requests/{id}/terminate — RR's terminate_market_vehicle_request (RR decides).
  Future<void> terminateVehicleHireRequest({required String marketVehicleId, required String terminationDate,
      String? rrToken}) async {
    await _apiService.dio.post(
      '/api/rr/vehicle-hire-requests/$marketVehicleId/terminate',
      data: {if (rrToken != null) 'rr_token': rrToken, 'termination_date': terminationDate},
    );
  }

  /// GET /api/rr/partner-companies?user_id= — the companies this RR user belongs to (Add Vehicle owner companies).
  Future<List<Map<String, dynamic>>> getUserCompanies(String userId) async {
    final resp = await _apiService.dio.get('/api/rr/partner-companies', queryParameters: {'user_id': userId});
    return ((resp.data as Map?)?['companies'] as List? ?? []).cast<Map<String, dynamic>>();
  }

  /// GET /api/rr/states?q= and /api/rr/cities?q= — travel location pickers (Add Vehicle).
  Future<List<Map<String, dynamic>>> searchRrStates(String q) async {
    if (q.trim().length < 2) return [];
    final resp = await _apiService.dio.get('/api/rr/states', queryParameters: {'q': q});
    return ((resp.data as Map?)?['items'] as List? ?? []).cast<Map<String, dynamic>>();
  }

  Future<List<Map<String, dynamic>>> searchRrCities(String q) async {
    if (q.trim().length < 2) return [];
    final resp = await _apiService.dio.get('/api/rr/cities', queryParameters: {'q': q});
    return ((resp.data as Map?)?['items'] as List? ?? []).cast<Map<String, dynamic>>();
  }

  /// GET /api/rr/engine-makers — RR companies that make engines (Create model's maker list).
  Future<List<Map<String, dynamic>>> getEngineMakers() async {
    final resp = await _apiService.dio.get('/api/rr/engine-makers');
    return ((resp.data as Map?)?['items'] as List? ?? []).cast<Map<String, dynamic>>();
  }

  /// POST /api/rr/vehicle-engine-models — RR web's "Create model" (fields as RR web's form; empty ones left out).
  Future<Map<String, dynamic>> createVehicleEngineModel(Map<String, dynamic> fields) async {
    final resp = await _apiService.dio.post('/api/rr/vehicle-engine-models', data: fields);
    return Map<String, dynamic>.from(resp.data as Map);
  }

  /// GET /api/rr/enums?name= — RR's enum lists (VehicleBodyTypes, BodyCapacityUnit).
  Future<List<String>> getRrEnum(String name) async {
    final resp = await _apiService.dio.get('/api/rr/enums', queryParameters: {'name': name});
    return ((resp.data as Map?)?['values'] as List? ?? []).cast<String>();
  }

  /// POST /api/rr/vehicle-hire-requests/{id}/review — approve or reject
  Future<void> reviewVehicleHireRequest({
    required String marketVehicleId,
    String? rrToken,
    required String status, // "Approved" | "Rejected"
    String? approvedStartDate,
    String? approvedEndDate,
  }) async {
    await _apiService.dio.post(
      '/api/rr/vehicle-hire-requests/$marketVehicleId/review',
      data: {
        if (rrToken != null) 'rr_token': rrToken,
        'status': status,
        if (approvedStartDate != null) 'approved_start_date': approvedStartDate,
        if (approvedEndDate != null) 'approved_end_date': approvedEndDate,
      },
    );
  }

  // ─── RC search + hire history (read-only reference on Hire Vehicle) ───────────

  /// GET /api/rr/vehicles/search-by-rc — autocomplete as the user types an
  /// RC number prefix, e.g. "RJ14"
  Future<List<Map<String, dynamic>>> searchVehiclesByRc(String q, [String? rrToken]) async {
    final resp = await _apiService.dio.get(
      '/api/rr/vehicles/search-by-rc',
      queryParameters: {'q': q, if (rrToken != null) 'rr_token': rrToken},
    );
    final items = (resp.data as Map<String, dynamic>)['items'] as List? ?? [];
    return items.cast<Map<String, dynamic>>();
  }

  // ─── RR records: Vehicles (side menu "RR records", step 2) ───────────────────────

  /// GET /api/rr/records/vehicles — RR web's Vehicles list with its Find filters, newest first, paged. Returns
  /// {items, page, per_page, total, has_more}; each item has vehicle_id, rc_number, model, owner, company, travel_places,
  /// verification. Every filter is optional; [rc] matches any part of the RC.
  Future<Map<String, dynamic>> listRrVehicles({
    String rc = '',
    String? stateId,
    String? cityId,
    String? companyId,
    String? ownerUserId,
    String? verification,
    int page = 1,
    int perPage = 20,
  }) async {
    final resp = await _apiService.dio.get('/api/rr/records/vehicles', queryParameters: {
      if (rc.isNotEmpty) 'rc': rc,
      if (stateId != null) 'state_id': stateId,
      if (cityId != null) 'city_id': cityId,
      if (companyId != null) 'company_id': companyId,
      if (ownerUserId != null) 'owner_user_id': ownerUserId,
      if (verification != null) 'verification': verification,
      'page': page,
      'per_page': perPage,
    });
    return Map<String, dynamic>.from(resp.data as Map);
  }

  /// GET /api/rr/records/vehicles/{id} — one RR web vehicle with every section RR web's Edit shows (also what Clone copies).
  Future<Map<String, dynamic>> getRrVehicle(String vehicleId) async {
    final resp = await _apiService.dio.get('/api/rr/records/vehicles/$vehicleId');
    return Map<String, dynamic>.from(resp.data as Map);
  }

  /// GET /api/rr/vehicles/{id}/hire-history — every hire ever recorded for
  /// one vehicle, any status, read-only reference (not the pending-only
  /// list getVehicleHireRequests returns)
  Future<List<Map<String, dynamic>>> getVehicleHireHistory(String vehicleId, [String? rrToken]) async {
    final resp = await _apiService.dio.get(
      '/api/rr/vehicles/$vehicleId/hire-history',
      queryParameters: {if (rrToken != null) 'rr_token': rrToken},
    );
    final items = (resp.data as Map<String, dynamic>)['items'] as List? ?? [];
    return items.cast<Map<String, dynamic>>();
  }

  /// POST /api/rr/vehicle-hire-requests — request to hire a vehicle you don't own
  Future<Map<String, dynamic>> createVehicleHireRequest({
    String? rrToken,
    required String vehicleId,
    String? ownerUserId,
    String? ownerCompanyId,
    String? hirerUserId,
    String? hirerCompanyId,
    String? requestedStartDate,
    String? requestedEndDate,
  }) async {
    final resp = await _apiService.dio.post(
      '/api/rr/vehicle-hire-requests',
      data: {
        if (rrToken != null) 'rr_token': rrToken,
        'vehicle_id': vehicleId,
        'owner_user_id': ownerUserId,
        'owner_company_id': ownerCompanyId,
        'hirer_user_id': hirerUserId,
        'hirer_company_id': hirerCompanyId,
        'requested_start_date': requestedStartDate,
        'requested_end_date': requestedEndDate,
      },
    );
    return Map<String, dynamic>.from(resp.data);
  }

  /// GET /api/rr/user-vehicles — vehicles personally owned by an RR user
  Future<List<Map<String, dynamic>>> getUserVehicles(String userId, [String? rrToken]) async {
    final resp = await _apiService.dio.get(
      '/api/rr/user-vehicles',
      queryParameters: {'user_id': userId, if (rrToken != null) 'rr_token': rrToken},
    );
    final vehicles = (resp.data as Map<String, dynamic>)['vehicles'] as List? ?? [];
    return vehicles.cast<Map<String, dynamic>>();
  }

  /// GET /api/rr/company-vehicles — vehicles owned by an RR company
  Future<List<Map<String, dynamic>>> getCompanyVehicles(String companyId, [String? rrToken]) async {
    final resp = await _apiService.dio.get(
      '/api/rr/company-vehicles',
      queryParameters: {'company_id': companyId, if (rrToken != null) 'rr_token': rrToken},
    );
    final vehicles = (resp.data as Map<String, dynamic>)['vehicles'] as List? ?? [];
    return vehicles.cast<Map<String, dynamic>>();
  }
}
