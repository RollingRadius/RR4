import 'package:flutter/material.dart';

import 'package:fleet_management/l10n/app_localizations.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/rr_quick_add/add_rr_company_screen.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/rr_records/rr_records_ui.dart';
import 'package:fleet_management/providers/rr_sync_provider.dart';

/// RR records, step 1 (md/RR_QUICK_ADD_REDESIGN_PLAN.md section 3): the record type opens to its search; today's Add form
/// lives behind the orange button. Details / Edit / Clone / Delete and RR web's Find filters come in the next steps.

/// Companies: search RR web by company name (RR's search returns up to 5), Add company.
class RrCompaniesScreen extends StatelessWidget {
  const RrCompaniesScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return RrRecordSearchScreen(
      title: l10n.rrRecordsCompanies,
      hint: l10n.rrRecordsCompanyHint,
      capitalization: TextCapitalization.words,
      maxResults: 5,
      search: (ref, q) => ref.read(rrSyncApiProvider).searchRrCompanies(q),
      rowBuilder: (context, c) => RrRecordRow(title: c['name'] as String? ?? ''),
      addLabel: l10n.lpDashAddCompany,
      addIcon: Icons.apartment_outlined,
      addScreen: (q) => AddRrCompanyScreen(initialName: q),
    );
  }
}
