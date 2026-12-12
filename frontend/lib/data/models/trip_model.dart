import 'dart:convert';

class TripModel {
  final String id;
  final String tripNumber;
  final String? biltyNumber;
  final String origin;
  final String? originSub;
  final String destination;
  final String? destinationSub;
  final String loadItem;
  final String? weight;
  final double? tripAmount;
  final String? invoiceNumber;
  final String status;
  final String organizationId;
  final String? lpOrgName;
  final String? loadOwnerOrgId;
  final String? loadOwnerOrgName;
  final String? vehicleId;
  final String? vehiclePlate;
  final String? vehicleModel;
  final String? driverId;
  final String? driverName;
  final String? startDate;
  final String? endDate;
  final String? createdAt;
  /// + New Trip on an earlier date (RR's trip-level back date, migration 116); null = [createdAt].
  final String? rrBackEntryDate;
  final String? updatedAt;
  final int currentStage;
  /// Whether Field Executives must fill Stage 1 for this trip — a live
  /// LP/RR-ops-controlled switch, defaults to true.
  final bool s1Required;
  /// True once LP/RR-ops has manually released the driver from this trip
  /// early via "Stop Driver Tracking for this Trip" — reversible via
  /// "Resume Driver Tracking for this Trip".
  final bool driverTrackingStopped;

  // ── Stage 1 fields ───────────────────────────────────────────────────────────
  final String? s1DriverName;
  final String? s1DriverPhone;
  /// The truck's Helper (khalassi), an RR user; null = none (RR's trips.crew "Helper").
  final String? s1HelperRrUserId;
  final String? s1HelperName;
  final String? s1HelperPhone;
  final String? s1DrivingLicense;
  final String? s1DrivingLicenseUrl;
  final String? s1DrivingLicenseBackUrl;
  final String? s1Aadhaar;
  final String? s1AadhaarUrl;
  final String? s1AadhaarBackUrl;
  final String? s1Rc;
  final String? s1RcBack;
  final String? s1RcNumber;
  final String? s1Insurance;
  final String? s1InsuranceNumber;
  final String? s1Pollution;
  final String? s1PucNumber;
  final String? s1Fitness;
  final String? s1FitnessNumber;
  final String? s1Permit;
  final String? s1PermitNumber;
  final String? s1Pan;
  final String? s1TaxDeclaration;
  final String? s1PanNumber;              // truck owner's PAN number
  final String? s1TaxDeclarationExpiry;   // yyyy-MM-dd, tax declaration valid till
  final String? s1CancelledCheque;

  // ── Stage 2 fields ───────────────────────────────────────────────────────────
  final bool? s2SpecsVerified;
  final bool? s2DocsVerified;
  final bool? s2DriverDocsValid;
  final bool? s2EntryPermission;
  final String? s2LoadingSlipUrl;
  final String? s2DharamKantaLoc;
  final String? s2EmptyWeightKg;
  final String? s2EmptyWeightUnit;

  // ── Stage 3 fields ───────────────────────────────────────────────────────────
  final String? s3EmptyTruckWeightKg;
  final String? s3EmptyTruckWeightUnit;
  final String? s3LoadedTruckWeightKg;
  final String? s3LoadedTruckWeightUnit;
  final String? s3LoadedWeightSlipUrl;
  final String? s3BiltyUrl;   // legacy — replaced by e-way bill, no longer written
  final List<String>? s3MaterialDocUrls;
  final String? s3VehicleReachDatetime;   // RR loading.truck_reach_datetime
  final String? s3LoadingStartDatetime;   // RR loading.start_datetime
  final String? s3EwayBillNumber;
  final String? s3EwayBillUrl;
  final String? s3EwayBillIssueDate;
  final String? s3EwayBillExpiryDate;
  final String? s3InvoiceNumber;
  final double? s3ActualInvoiceValue;
  // Stage 3 checklist as saved (shown again when a saved Stage 3 is reopened)
  final bool? s3DriverParked;
  final bool? s3DocsSubmitted;
  final bool? s3SecurityVerified;
  final bool? s3DriverExitedCabin;
  final bool? s3WheelStoppers;
  final bool? s3SafetyGear;

  // ── Stage 4 fields ───────────────────────────────────────────────────────────
  final bool? s4TruckMoved;
  final bool? s4SecurityVerified;
  final bool? s4BiltyChecked;
  final bool? s4WeightChecked;
  final bool? s4MaterialChecked;
  final String? s4CompletedAt;
  final String? s4NotifiedAt;
  final String? s4DieselReceiptUrl;   // uploaded after truck exits factory
  final String? s4VehicleExitDatetime;   // RR loading.end_datetime
  final String? s4BiltyNumber;   // RR parcels.documents.bilty
  final String? s4BiltyUrl;      // RR parcels.documents.manual_bilty.photos[].manual_photo
  final String? s4BiltyDate;     // optional backdating, matches RR web's own field
  final bool? s4BiltySynced;     // true once RR's one-time bilty-number assignment succeeds — locks the field
  final String? s4MaterialVerificationUrl;   // RR4-only for now — not synced to RR yet

  // ── Stage 5 fields — Unloading ────────────────────────────────────────────────
  final String?  s5PodUrl;
  final double?  s5HaltingCharge;
  final String?  s5SubmittedBy;
  final String?  s5CompletedAt;
  final String?  s5VehicleReachDatetime;     // RR unloading.truck_reach_datetime
  final String?  s5UnloadingStartDatetime;   // RR unloading.start_datetime
  final String?  s5UnloadingEndDatetime;     // RR unloading.end_datetime

  // ── Stage authorship (who submitted each stage) ───────────────────────────────
  final String? s1SubmittedBy;
  final String? s2SubmittedBy;
  final String? s3SubmittedBy;
  final String? s4SubmittedBy;

  // ── Stage submitter usernames (resolved by backend) ────────────────────────
  final String? s1SubmittedByUsername;
  final String? s2SubmittedByUsername;
  final String? s3SubmittedByUsername;
  final String? s4SubmittedByUsername;
  final String? s5SubmittedByUsername;

  // ── Stage claims (who is currently working on each stage) ─────────────────────
  final String? s1ClaimedBy;
  final String? s2ClaimedBy;
  final String? s3ClaimedBy;
  final String? s4ClaimedBy;

  // ── Linked load requirement (if trip was created from a load) ────────────────
  final String? loadRequirementId;

  // ── Transporter assignment ────────────────────────────────────────────────────
  final String? transporterUserId;
  final String? transporterName;
  final String? transporterPhone;

  // ── RR route/cargo fields ─────────────────────────────────────────────────────
  final String? originRrCityId;
  final String? destinationRrCityId;
  final String? materialRrId;
  final double? weightValue;
  final String? weightUnit;
  final String? vehicleBodyType;
  final double? invoiceValue;

  // ── RR parcel / address fields ────────────────────────────────────────────────
  final String? consignorName;
  final String? consignorGstin;
  final String? consigneeName;
  final String? consigneeGstin;
  final String? pickupAddressLine1;
  final String? pickupAddressLine2;
  final String? pickupPin;
  final bool?   pickupNoEntryZone;
  final String? unloadAddressLine1;
  final String? unloadAddressLine2;
  final String? unloadPin;
  final bool?   unloadNoEntryZone;
  final String? depotCode;
  final String? parcelDescription;
  final bool?   partLoad;
  final String? vehicleNumber;
  final String? rrVehicleId;
  final String? rrDriverId;
  final String? axleType;
  final int?    numberOfWheels;
  final double? expectedFreight;

  // ── RR party fields ───────────────────────────────────────────────────────────
  final String? consignorRrCompanyId;
  final String? consigneeRrCompanyId;
  final String? rrOpsUserId;

  // ── RR transporter (vehicle provider) ────────────────────────────────────────
  final String? transporterRrCompanyId;

  // ── RR sync state ─────────────────────────────────────────────────────────────
  final String? rrTripId;
  final String? rrTripCreatedAt;   // when the RR trip was created - RR refuses a bilty date before it
  final String? rrTripNumber;
  final String? rrParcelId;
  final String? rrBookingId;
  final String? rrLoadingSlipUrl;
  final String? rrSyncStatus;
  /// A sync of this trip is running on the server right now.
  final bool rrSyncing;
  /// Something saved here is not in RR yet.
  final bool rrUnsent;
  final String? rrSyncError;
  final String? rrSyncedAt;
  final String? movedToRecordsAt;
  /// null = booked as before (never cancelled); 'booking_cancelled' = the truck booking was cancelled from the app
  /// and no truck is booked now; 'rebooked' = booked again after a cancel (md/RR_BOOKING_CANCEL_RULES.md).
  final String? bookingStatus;
  bool get isBookingCancelled => bookingStatus == 'booking_cancelled';
  /// When RR web last changed this trip's booking (cancel / truck / driver) and the trip followed (2026-11-24).
  final String? rrWebChangedAt;
  /// The trip has had a booking or trip cancel from the app, or a booking change on RR web (only then is its
  /// Cancellations list loaded).
  bool get hasCancellations => bookingStatus != null || rrWebChangedAt != null;

  // ── Per-stage RR sync tracking ──
  final String? rrS1SyncStatus;
  final String? rrS1SyncError;
  final String? rrS2SyncStatus;
  final String? rrS2SyncError;
  final String? rrS3SyncStatus;
  final String? rrS3SyncError;
  final String? rrS4SyncStatus;
  final String? rrS4SyncError;
  final String? rrS5SyncStatus;
  final String? rrS5SyncError;

  // ── Draft (cross-device in-progress form data) ────────────────────────────────
  final Map<String, dynamic>? draftData;

  // ── Per-field attribution (fieldKey → @username, persists across submits) ──
  final Map<String, dynamic>? fieldAttributions;

  const TripModel({
    required this.id,
    required this.tripNumber,
    this.biltyNumber,
    required this.origin,
    this.originSub,
    required this.destination,
    this.destinationSub,
    required this.loadItem,
    this.weight,
    this.tripAmount,
    this.invoiceNumber,
    required this.status,
    required this.organizationId,
    this.lpOrgName,
    this.loadOwnerOrgId,
    this.loadOwnerOrgName,
    this.vehicleId,
    this.vehiclePlate,
    this.vehicleModel,
    this.driverId,
    this.driverName,
    this.startDate,
    this.endDate,
    this.createdAt,
    this.rrBackEntryDate,
    this.updatedAt,
    this.currentStage = 0,
    this.s1Required = true,
    this.driverTrackingStopped = false,
    this.s1DriverName,
    this.s1DriverPhone,
    this.s1HelperRrUserId,
    this.s1HelperName,
    this.s1HelperPhone,
    this.s1DrivingLicense,
    this.s1DrivingLicenseUrl,
    this.s1DrivingLicenseBackUrl,
    this.s1Aadhaar,
    this.s1AadhaarUrl,
    this.s1AadhaarBackUrl,
    this.s1Rc,
    this.s1RcBack,
    this.s1RcNumber,
    this.s1Insurance,
    this.s1InsuranceNumber,
    this.s1Pollution,
    this.s1PucNumber,
    this.s1Fitness,
    this.s1FitnessNumber,
    this.s1Permit,
    this.s1PermitNumber,
    this.s1Pan,
    this.s1TaxDeclaration,
    this.s1PanNumber,
    this.s1TaxDeclarationExpiry,
    this.s1CancelledCheque,
    this.s2SpecsVerified,
    this.s2DocsVerified,
    this.s2DriverDocsValid,
    this.s2EntryPermission,
    this.s2LoadingSlipUrl,
    this.s2DharamKantaLoc,
    this.s2EmptyWeightKg,
    this.s2EmptyWeightUnit,
    this.s3EmptyTruckWeightKg,
    this.s3EmptyTruckWeightUnit,
    this.s3LoadedTruckWeightKg,
    this.s3LoadedTruckWeightUnit,
    this.s3LoadedWeightSlipUrl,
    this.s3BiltyUrl,
    this.s3MaterialDocUrls,
    this.s3VehicleReachDatetime,
    this.s3LoadingStartDatetime,
    this.s3EwayBillNumber,
    this.s3EwayBillUrl,
    this.s3EwayBillIssueDate,
    this.s3EwayBillExpiryDate,
    this.s3InvoiceNumber,
    this.s3ActualInvoiceValue,
    this.s3DriverParked,
    this.s3DocsSubmitted,
    this.s3SecurityVerified,
    this.s3DriverExitedCabin,
    this.s3WheelStoppers,
    this.s3SafetyGear,
    this.s4TruckMoved,
    this.s4SecurityVerified,
    this.s4BiltyChecked,
    this.s4WeightChecked,
    this.s4MaterialChecked,
    this.s4CompletedAt,
    this.s4NotifiedAt,
    this.s4DieselReceiptUrl,
    this.s4VehicleExitDatetime,
    this.s4BiltyNumber,
    this.s4BiltyUrl,
    this.s4BiltyDate,
    this.s4BiltySynced,
    this.s4MaterialVerificationUrl,
    this.s5PodUrl,
    this.s5HaltingCharge,
    this.s5SubmittedBy,
    this.s5CompletedAt,
    this.s5VehicleReachDatetime,
    this.s5UnloadingStartDatetime,
    this.s5UnloadingEndDatetime,
    this.s1SubmittedBy,
    this.s2SubmittedBy,
    this.s3SubmittedBy,
    this.s4SubmittedBy,
    this.s1SubmittedByUsername,
    this.s2SubmittedByUsername,
    this.s3SubmittedByUsername,
    this.s4SubmittedByUsername,
    this.s5SubmittedByUsername,
    this.s1ClaimedBy,
    this.s2ClaimedBy,
    this.s3ClaimedBy,
    this.s4ClaimedBy,
    this.loadRequirementId,
    this.transporterUserId,
    this.transporterName,
    this.transporterPhone,
    this.originRrCityId,
    this.destinationRrCityId,
    this.materialRrId,
    this.weightValue,
    this.weightUnit,
    this.vehicleBodyType,
    this.invoiceValue,
    this.consignorName,
    this.consignorGstin,
    this.consigneeName,
    this.consigneeGstin,
    this.pickupAddressLine1,
    this.pickupAddressLine2,
    this.pickupPin,
    this.pickupNoEntryZone,
    this.unloadAddressLine1,
    this.unloadAddressLine2,
    this.unloadPin,
    this.unloadNoEntryZone,
    this.depotCode,
    this.parcelDescription,
    this.partLoad,
    this.vehicleNumber,
    this.rrVehicleId,
    this.rrDriverId,
    this.axleType,
    this.numberOfWheels,
    this.expectedFreight,
    this.consignorRrCompanyId,
    this.consigneeRrCompanyId,
    this.rrOpsUserId,
    this.transporterRrCompanyId,
    this.rrTripId,
    this.rrTripCreatedAt,
    this.rrTripNumber,
    this.rrParcelId,
    this.rrBookingId,
    this.rrLoadingSlipUrl,
    this.rrSyncStatus,
    this.rrSyncing = false,
    this.rrUnsent = false,
    this.rrSyncError,
    this.rrSyncedAt,
    this.movedToRecordsAt,
    this.bookingStatus,
    this.rrWebChangedAt,
    this.rrS1SyncStatus,
    this.rrS1SyncError,
    this.rrS2SyncStatus,
    this.rrS2SyncError,
    this.rrS3SyncStatus,
    this.rrS3SyncError,
    this.rrS4SyncStatus,
    this.rrS4SyncError,
    this.rrS5SyncStatus,
    this.rrS5SyncError,
    this.draftData,
    this.fieldAttributions,
  });

  bool get isOngoing => status == 'ongoing';
  bool get isPending => status == 'pending';
  bool get isCompleted => status == 'completed';
  bool get isCancelled => status == 'cancelled';
  bool get hasVehicle => vehicleId != null;
  // POD + unloading end time entered (Stage 5 submitted) — independent of
  // `status`, which only flips to 'completed' via the separate manual
  // complete-trip action.
  bool get isStage5Complete => s5CompletedAt != null;

  /// Stages RR did not take at the last sync (failed, or no RR login) with the reason.
  List<(int, String?)> get rrFailedStages => [
        for (final (n, status, error) in [
          (1, rrS1SyncStatus, rrS1SyncError),
          (2, rrS2SyncStatus, rrS2SyncError),
          (3, rrS3SyncStatus, rrS3SyncError),
          (4, rrS4SyncStatus, rrS4SyncError),
          (5, rrS5SyncStatus, rrS5SyncError),
        ])
          if (status == 'failed' || status == 'auth_required') (n, error),
      ];

  /// RR refused the trip itself, or a stage of it.
  bool get rrSyncFailed => rrSyncStatus == 'failed' || rrFailedStages.isNotEmpty;

  /// The trip is in RR and everything saved here was sent. Stage 3 / 5 are looked at too: trips saved before
  /// rr_unsent existed have no mark. (A Stage 2 without a loading slip has nothing to send.)
  bool get rrAllSent =>
      rrTripId != null && !rrUnsent && !rrSyncFailed &&
      (currentStage < 3 || rrS3SyncStatus == 'synced') &&
      (currentStage < 5 || rrSyncStatus == 'pod_synced');

  factory TripModel.fromJson(Map<String, dynamic> json) {
    return TripModel(
      id: json['id'] as String,
      tripNumber: json['trip_number'] as String,
      biltyNumber: json['bilty_number'] as String?,
      origin: json['origin'] as String,
      originSub: json['origin_sub'] as String?,
      destination: json['destination'] as String,
      destinationSub: json['destination_sub'] as String?,
      loadItem: json['load_item'] as String,
      weight: json['weight'] as String?,
      tripAmount: (json['trip_amount'] as num?)?.toDouble(),
      invoiceNumber: json['invoice_number'] as String?,
      status: json['status'] as String? ?? 'ongoing',
      organizationId: json['organization_id'] as String,
      lpOrgName: json['lp_org_name'] as String?,
      loadOwnerOrgId: json['load_owner_org_id'] as String?,
      loadOwnerOrgName: json['load_owner_org_name'] as String?,
      vehicleId: json['vehicle_id'] as String?,
      vehiclePlate: json['vehicle_plate'] as String?,
      vehicleModel: json['vehicle_model'] as String?,
      driverId: json['driver_id'] as String?,
      driverName: json['driver_name'] as String?,
      startDate: json['start_date'] as String?,
      endDate: json['end_date'] as String?,
      createdAt: json['created_at'] as String?,
      rrBackEntryDate: json['rr_back_entry_date'] as String?,
      updatedAt: json['updated_at'] as String?,
      currentStage: json['current_stage'] as int? ?? 0,
      s1Required: json['s1_required'] as bool? ?? true,
      driverTrackingStopped: json['driver_tracking_stopped'] as bool? ?? false,
      s1DriverName: json['s1_driver_name'] as String?,
      s1DriverPhone: json['s1_driver_phone'] as String?,
      s1HelperRrUserId: json['s1_helper_rr_user_id'] as String?,
      s1HelperName: json['s1_helper_name'] as String?,
      s1HelperPhone: json['s1_helper_phone'] as String?,
      s1DrivingLicense: json['s1_driving_license'] as String?,
      s1DrivingLicenseUrl: json['s1_driving_license_url'] as String?,
      s1DrivingLicenseBackUrl: json['s1_driving_license_back_url'] as String?,
      s1Aadhaar: json['s1_aadhaar'] as String?,
      s1AadhaarUrl: json['s1_aadhaar_url'] as String?,
      s1AadhaarBackUrl: json['s1_aadhaar_back_url'] as String?,
      s1Rc: json['s1_rc'] as String?,
      s1RcBack: json['s1_rc_back'] as String?,
      s1RcNumber: json['s1_rc_number'] as String?,
      s1Insurance: json['s1_insurance'] as String?,
      s1InsuranceNumber: json['s1_insurance_number'] as String?,
      s1Pollution: json['s1_pollution'] as String?,
      s1PucNumber: json['s1_puc_number'] as String?,
      s1Fitness: json['s1_fitness'] as String?,
      s1FitnessNumber: json['s1_fitness_number'] as String?,
      s1Permit: json['s1_permit'] as String?,
      s1PermitNumber: json['s1_permit_number'] as String?,
      s1Pan: json['s1_pan'] as String?,
      s1TaxDeclaration: json['s1_tax_declaration'] as String?,
      s1PanNumber: json['s1_pan_number'] as String?,
      s1TaxDeclarationExpiry: json['s1_tax_declaration_expiry'] as String?,
      s1CancelledCheque: json['s1_cancelled_cheque'] as String?,
      s2SpecsVerified: json['s2_specs_verified'] as bool?,
      s2DocsVerified: json['s2_docs_verified'] as bool?,
      s2DriverDocsValid: json['s2_driver_docs_valid'] as bool?,
      s2EntryPermission: json['s2_entry_permission'] as bool?,
      s2LoadingSlipUrl: json['s2_loading_slip_url'] as String?,
      s2DharamKantaLoc: json['s2_dharam_kanta_loc'] as String?,
      s2EmptyWeightKg: json['s2_empty_weight_kg'] as String?,
      s2EmptyWeightUnit: json['s2_empty_weight_unit'] as String?,
      s3EmptyTruckWeightKg: json['s3_empty_truck_weight_kg'] as String?,
      s3EmptyTruckWeightUnit: json['s3_empty_truck_weight_unit'] as String?,
      s3LoadedTruckWeightKg: json['s3_loaded_truck_weight_kg'] as String?,
      s3LoadedTruckWeightUnit: json['s3_loaded_truck_weight_unit'] as String?,
      s3LoadedWeightSlipUrl: json['s3_loaded_weight_slip_url'] as String?,
      s3BiltyUrl: json['s3_bilty_url'] as String?,
      s3MaterialDocUrls: _parseUrlList(json['s3_material_doc_urls']),
      s3VehicleReachDatetime: json['s3_vehicle_reach_datetime'] as String?,
      s3LoadingStartDatetime: json['s3_loading_start_datetime'] as String?,
      s3EwayBillNumber: json['s3_eway_bill_number'] as String?,
      s3EwayBillUrl: json['s3_eway_bill_url'] as String?,
      s3EwayBillIssueDate: json['s3_eway_bill_issue_date'] as String?,
      s3EwayBillExpiryDate: json['s3_eway_bill_expiry_date'] as String?,
      s3InvoiceNumber: json['s3_invoice_number'] as String?,
      s3ActualInvoiceValue: (json['s3_actual_invoice_value'] as num?)?.toDouble(),
      s3DriverParked:      json['s3_driver_parked']       as bool?,
      s3DocsSubmitted:     json['s3_docs_submitted']      as bool?,
      s3SecurityVerified:  json['s3_security_verified']   as bool?,
      s3DriverExitedCabin: json['s3_driver_exited_cabin'] as bool?,
      s3WheelStoppers:     json['s3_wheel_stoppers']      as bool?,
      s3SafetyGear:        json['s3_safety_gear']         as bool?,
      s4TruckMoved:       json['s4_truck_moved']       as bool?,
      s4SecurityVerified: json['s4_security_verified'] as bool?,
      s4BiltyChecked:     json['s4_bilty_checked']     as bool?,
      s4WeightChecked:    json['s4_weight_checked']     as bool?,
      s4MaterialChecked:  json['s4_material_checked']   as bool?,
      s4CompletedAt:      json['s4_completed_at']        as String?,
      s4NotifiedAt:       json['s4_notified_at']         as String?,
      s4DieselReceiptUrl: json['s4_diesel_receipt_url']  as String?,
      s4VehicleExitDatetime: json['s4_vehicle_exit_datetime'] as String?,
      s4BiltyNumber:      json['s4_bilty_number']        as String?,
      s4BiltyUrl:         json['s4_bilty_url']           as String?,
      s4BiltyDate:        json['s4_bilty_date']          as String?,
      s4BiltySynced:      json['s4_bilty_synced']        as bool?,
      s4MaterialVerificationUrl: json['s4_material_verification_url'] as String?,
      s5PodUrl:           json['s5_pod_url']             as String?,
      s5HaltingCharge:    (json['s5_halting_charge'] as num?)?.toDouble(),
      s5SubmittedBy:      json['s5_submitted_by']        as String?,
      s5CompletedAt:      json['s5_completed_at']        as String?,
      s5VehicleReachDatetime:     json['s5_vehicle_reach_datetime'] as String?,
      s5UnloadingStartDatetime:   json['s5_unloading_start_datetime'] as String?,
      s5UnloadingEndDatetime:     json['s5_unloading_end_datetime'] as String?,
      s1SubmittedBy:          json['s1_submitted_by']           as String?,
      s2SubmittedBy:          json['s2_submitted_by']           as String?,
      s3SubmittedBy:          json['s3_submitted_by']           as String?,
      s4SubmittedBy:          json['s4_submitted_by']           as String?,
      s1SubmittedByUsername:  json['s1_submitted_by_username']  as String?,
      s2SubmittedByUsername:  json['s2_submitted_by_username']  as String?,
      s3SubmittedByUsername:  json['s3_submitted_by_username']  as String?,
      s4SubmittedByUsername:  json['s4_submitted_by_username']  as String?,
      s5SubmittedByUsername:  json['s5_submitted_by_username']  as String?,
      s1ClaimedBy:        json['s1_claimed_by']         as String?,
      s2ClaimedBy:        json['s2_claimed_by']         as String?,
      s3ClaimedBy:        json['s3_claimed_by']         as String?,
      s4ClaimedBy:        json['s4_claimed_by']         as String?,
      loadRequirementId:  json['load_requirement_id']   as String?,
      transporterUserId:  json['transporter_user_id']   as String?,
      transporterName:    json['transporter_name']       as String?,
      transporterPhone:   json['transporter_phone']      as String?,
      originRrCityId:       json['origin_rr_city_id']       as String?,
      destinationRrCityId:  json['destination_rr_city_id']  as String?,
      materialRrId:         json['material_rr_id']          as String?,
      weightValue:          (json['weight_value'] as num?)?.toDouble(),
      weightUnit:           json['weight_unit']             as String?,
      vehicleBodyType:      json['vehicle_body_type']       as String?,
      invoiceValue:            (json['invoice_value'] as num?)?.toDouble(),
      consignorName:           json['consignor_name']           as String?,
      consignorGstin:          json['consignor_gstin']          as String?,
      consigneeName:           json['consignee_name']           as String?,
      consigneeGstin:          json['consignee_gstin']          as String?,
      pickupAddressLine1:      json['pickup_address_line1']     as String?,
      pickupAddressLine2:      json['pickup_address_line2']     as String?,
      pickupPin:               json['pickup_pin']               as String?,
      pickupNoEntryZone:       json['pickup_no_entry_zone']     as bool?,
      unloadAddressLine1:      json['unload_address_line1']     as String?,
      unloadAddressLine2:      json['unload_address_line2']     as String?,
      unloadPin:               json['unload_pin']               as String?,
      unloadNoEntryZone:       json['unload_no_entry_zone']     as bool?,
      depotCode:               json['depot_code']               as String?,
      parcelDescription:       json['parcel_description']       as String?,
      partLoad:                json['part_load']                as bool?,
      vehicleNumber:           json['vehicle_number']           as String?,
      rrVehicleId:             json['rr_vehicle_id']            as String?,
      rrDriverId:              json['rr_driver_id']             as String?,
      axleType:                json['axle_type']                as String?,
      numberOfWheels:          json['number_of_wheels']         as int?,
      expectedFreight:         (json['expected_freight'] as num?)?.toDouble(),
      consignorRrCompanyId:    json['consignor_rr_company_id'] as String?,
      consigneeRrCompanyId:    json['consignee_rr_company_id'] as String?,
      rrOpsUserId:             json['rr_ops_user_id'] as String?,
      transporterRrCompanyId:  json['transporter_rr_company_id'] as String?,
      rrTripId:                json['rr_trip_id'] as String?,
      rrTripCreatedAt:         json['rr_trip_created_at'] as String?,
      rrTripNumber:            json['rr_trip_number'] as String?,
      rrParcelId:              json['rr_parcel_id'] as String?,
      rrBookingId:             json['rr_booking_id'] as String?,
      rrLoadingSlipUrl:        json['rr_loading_slip_url'] as String?,
      rrSyncStatus:            json['rr_sync_status'] as String?,
      rrSyncing:               json['rr_syncing'] == true,
      rrUnsent:                json['rr_unsent'] == true,
      rrSyncError:             json['rr_sync_error'] as String?,
      rrSyncedAt:              json['rr_synced_at'] as String?,
      movedToRecordsAt:        json['moved_to_records_at'] as String?,
      bookingStatus:           json['booking_status'] as String?,
      rrWebChangedAt:          json['rr_web_changed_at'] as String?,
      rrS1SyncStatus:          json['rr_s1_sync_status'] as String?,
      rrS1SyncError:           json['rr_s1_sync_error'] as String?,
      rrS2SyncStatus:          json['rr_s2_sync_status'] as String?,
      rrS2SyncError:           json['rr_s2_sync_error'] as String?,
      rrS3SyncStatus:          json['rr_s3_sync_status'] as String?,
      rrS3SyncError:           json['rr_s3_sync_error'] as String?,
      rrS4SyncStatus:          json['rr_s4_sync_status'] as String?,
      rrS4SyncError:           json['rr_s4_sync_error'] as String?,
      rrS5SyncStatus:          json['rr_s5_sync_status'] as String?,
      rrS5SyncError:           json['rr_s5_sync_error'] as String?,
      draftData:               json['draft_data'] as Map<String, dynamic>?,
      fieldAttributions:       json['field_attributions'] as Map<String, dynamic>?,
    );
  }

  /// True once anyone (LP, RR-ops, FE or the transporter) has uploaded the loading slip.
  bool get hasLoadingSlip => s2LoadingSlipUrl != null || rrLoadingSlipUrl != null;

  /// True when the trip is at the loading slip sub-stage (stage 2, slip not yet uploaded).
  bool get isAtLoadingSlipStage =>
      currentStage == 2 && !hasLoadingSlip;

  static List<String>? _parseUrlList(dynamic value) {
    if (value == null) return null;
    if (value is List) return List<String>.from(value);
    if (value is String && value.isNotEmpty) {
      try {
        final decoded = jsonDecode(value);
        if (decoded is List) return List<String>.from(decoded);
      } catch (_) {}
    }
    return null;
  }
}

class TripLocationModel {
  final String tripId;
  final String tripNumber;
  final String? vehicleId;
  final String? driverId;
  final bool hasLocation;
  final double? latitude;
  final double? longitude;
  final double? speed;
  final double? heading;
  final String? timestamp;
  final String? message;

  const TripLocationModel({
    required this.tripId,
    required this.tripNumber,
    this.vehicleId,
    this.driverId,
    required this.hasLocation,
    this.latitude,
    this.longitude,
    this.speed,
    this.heading,
    this.timestamp,
    this.message,
  });

  factory TripLocationModel.fromJson(Map<String, dynamic> json) {
    return TripLocationModel(
      tripId: json['trip_id'] as String,
      tripNumber: json['trip_number'] as String,
      vehicleId: json['vehicle_id'] as String?,
      driverId: json['driver_id'] as String?,
      hasLocation: json['has_location'] as bool? ?? false,
      latitude: (json['latitude'] as num?)?.toDouble(),
      longitude: (json['longitude'] as num?)?.toDouble(),
      speed: (json['speed'] as num?)?.toDouble(),
      heading: (json['heading'] as num?)?.toDouble(),
      timestamp: json['timestamp'] as String?,
      message: json['message'] as String?,
    );
  }
}

/// One GPS ping of a trip's driver trail.
class TrailPoint {
  final double latitude;
  final double longitude;
  const TrailPoint(this.latitude, this.longitude);
}

/// A stretch where the driver's location was off. It sits between
/// `points[index]` and `points[index + 1]` of the trail. `minutes` comes from
/// the two real ping timestamps; `route` and `distanceKm` are set only when
/// status is `ok` (otherwise: pending, near, suspicious) and no line is drawn.
class TrailGap {
  final int index;
  final double minutes;
  final double straightKm;
  final String status;
  final double? distanceKm;
  final List<TrailPoint> route;
  final String? provider;
  final String? mode;

  const TrailGap({
    required this.index,
    required this.minutes,
    required this.straightKm,
    required this.status,
    this.distanceKm,
    this.route = const [],
    this.provider,
    this.mode,
  });

  factory TrailGap.fromJson(Map<String, dynamic> json) {
    final raw = json['route_points'] as List<dynamic>? ?? [];
    return TrailGap(
      index: (json['index'] as num).toInt(),
      minutes: (json['minutes'] as num).toDouble(),
      straightKm: (json['straight_km'] as num).toDouble(),
      status: json['status'] as String? ?? 'pending',
      distanceKm: (json['distance_km'] as num?)?.toDouble(),
      route: raw
          .map((p) => TrailPoint(
                (p[0] as num).toDouble(),
                (p[1] as num).toDouble(),
              ))
          .toList(),
      provider: json['provider'] as String?,
      mode: json['mode'] as String?,
    );
  }
}

/// A trip's driver trail: the pings plus the "location was off" gaps in it.
class DriverTrail {
  final List<TrailPoint> points;
  final List<TrailGap> gaps;

  const DriverTrail({this.points = const [], this.gaps = const []});

  factory DriverTrail.fromJson(Map<String, dynamic> json) {
    final pts = json['points'] as List<dynamic>? ?? [];
    final gps = json['gaps'] as List<dynamic>? ?? [];
    return DriverTrail(
      points: pts
          .map((p) => TrailPoint(
                (p['latitude'] as num).toDouble(),
                (p['longitude'] as num).toDouble(),
              ))
          .toList(),
      gaps: gps
          .map((g) => TrailGap.fromJson(g as Map<String, dynamic>))
          .toList(),
    );
  }
}
