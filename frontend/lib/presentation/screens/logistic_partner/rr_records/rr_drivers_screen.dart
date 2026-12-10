import 'package:flutter/material.dart';

import 'package:fleet_management/l10n/app_localizations.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/rr_quick_add/add_rr_user_screen.dart';
import 'package:fleet_management/presentation/screens/logistic_partner/rr_records/rr_records_ui.dart';
import 'package:fleet_management/providers/rr_sync_provider.dart';

/// RR records, step 1 (md/RR_QUICK_ADD_REDESIGN_PLAN.md section 3): the record type opens to its search; today's Add form
/// lives behind the orange button. Details / Edit / Clone / Delete and RR web's Find filters come in the next steps.

/// Drivers: search RR web people by name, or by the full phone number (RR matches phones only in full), Add driver.
class RrDriversScreen extends StatelessWidget {
  const RrDriversScreen({super.key});

  static bool _digits(String q) => RegExp(r'^\d+$').hasMatch(q);

  static String _phone(String p) => p.length == 10 ? '${p.substring(0, 5)} ${p.substring(5)}' : p;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return RrRecordSearchScreen(
      title: l10n.rrRecordsDrivers,
      hint: l10n.rrRecordsDriverHint,
      capitalization: TextCapitalization.words,
      search: (ref, q) => ref.read(rrSyncApiProvider).searchRrUsers(q),
      queryNote: (q, l10n) => _digits(q) && q.length < 10 ? l10n.rrRecordsPhoneInFull : null,
      rowBuilder: (context, u) => RrRecordRow(
        title: u['name'] as String? ?? '',
        subtitle: _phone('${u['phone'] ?? ''}'),
      ),
      addLabel: l10n.lpDashAddDriver,
      addIcon: Icons.person_add_alt_outlined,
      addScreen: (q) => _digits(q) ? AddRrUserScreen(initialPhone: q) : AddRrUserScreen(initialName: q),
    );
  }
}
