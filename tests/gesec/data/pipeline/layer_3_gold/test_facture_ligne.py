from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Any, Optional

import psycopg
import pytest
from psycopg import sql

from gesec.data.db import get_data_database_url
from gesec.data.pipeline.db import TableWriter, load_rows_from_table
from gesec.data.pipeline.layer_2_silver.cpro_export_factur_x_ligne import (
    DEFAULT_TABLE_NAME as SILVER_FACTUR_X_LIGNE_TABLE_NAME,
)
from gesec.data.pipeline.layer_2_silver.cpro_export_facture_xml_facture import (
    DEFAULT_TABLE_NAME as SILVER_FACTURE_XML_FACTURE_TABLE_NAME,
)
from gesec.data.pipeline.layer_2_silver.cpro_export_facture_xml_ligne import (
    DEFAULT_TABLE_NAME as SILVER_FACTURE_XML_LIGNE_TABLE_NAME,
)
from gesec.data.pipeline.layer_2_silver.cpro_export_factures import (
    DEFAULT_TABLE_NAME as SILVER_FACTURE_DEFAULT_TABLE_NAME,
)
from gesec.data.pipeline.layer_2_silver.extract_pdf_ligne import DEFAULT_TABLE_NAME as SILVER_PDF_LIGNE_TABLE_NAME
from gesec.data.pipeline.layer_2_silver.schemas import (
    SilverCproExportFacture,
    SilverCproExportFactureXmlFacture,
    SilverCproExportFactureXmlLigne,
    SilverCproExportFacturXLigne,
    SilverExtractPdfLigne,
    SilverUgapExportFacture,
)
from gesec.data.pipeline.layer_2_silver.ugap_export_factures import (
    DEFAULT_TABLE_NAME as SILVER_UGAP_DEFAULT_TABLE_NAME,
)
from gesec.data.pipeline.layer_3_gold.constants import UGAP_SIREN
from gesec.data.pipeline.layer_3_gold.extract_pdf import CHECK_TABLE_NAME
from gesec.data.pipeline.layer_3_gold.facture_ligne import (
    FOURNISSEUR_IN_FINE_TABLE_NAME,
    TABLE_NAME,
    UGAP_LIGNE_TABLE_NAME,
    build_ugap_ligne,
    extract_numero_commande_ugap,
    iter_ugap_matches,
    match_ugap_window,
    normalize_reference,
    process_to_gold,
    resolve_fournisseur_in_fine,
)
from gesec.data.pipeline.layer_3_gold.schemas import (
    GoldCproExportFactureLigne,
    GoldFournisseurInFine,
    GoldUgapLigne,
)


def silver_facture(
    numero: str = "900000002",
    id_cpro: str = "cpro-1",
    fournisseur_identifiant: str = UGAP_SIREN,
) -> SilverCproExportFacture:
    return SilverCproExportFacture(
        source="cpro/exports/f.csv",
        source_idx=0,
        identifiant_chorus_pro=id_cpro,
        numero=numero,
        date_modification=date(2025, 1, 1),
        fournisseur_type_d_identifiant="SIREN",
        fournisseur_identifiant=fournisseur_identifiant,
        fournisseur_designation="UGAP",
        destinataire_type_d_identifiant="Structure avec N° SIRET",
        destinataire_identifiant="11000201100044",
        destinataire_designation="SERVICES DE L'ETAT POUR LA FACTURATION ELECTRONIQUE",
        destinataire_code_service="SERVICE",
        destinataire_service="Service",
        mt_ht=Decimal("100"),
        mt_ttc=Decimal("120"),
        montant_a_payer=Decimal("120"),
        devise_de_la_facture="EUR",
        numero_du_bon_de_commande="BC",
        numero_de_marche="MARCHE",
    )


def silver_facture_xml(
    id_cpro: str = "cpro-1",
    delivery_id: Optional[str] = "0900000001-0080000002",
) -> SilverCproExportFactureXmlFacture:
    return SilverCproExportFactureXmlFacture(
        id_cpro=id_cpro,
        xml_schema="UBL-Invoice-2",
        numero="700123456789",
        delivery_id=delivery_id,
    )


def silver_xml_ligne(
    id_cpro: str = "cpro-1",
    line_id: str = "00010",
    item_reference: str = "7000001",
) -> SilverCproExportFactureXmlLigne:
    return SilverCproExportFactureXmlLigne(
        id_cpro=id_cpro,
        xml_schema="UBL-Invoice-2",
        line_id=line_id,
        item_name="Article",
        item_description="Description",
        item_reference=item_reference,
        quantity=Decimal("1"),
        quantity_unit_code="",
        unit_price=Decimal("100"),
        line_amount_excl_tax=Decimal("100"),
        line_amount_incl_tax=Decimal("120"),
        line_amount_vat=Decimal("20"),
        currency="EUR",
    )


def silver_ugap_line(
    source_idx: str = "11_2025_dinum_1",
    numero: str = "900000001",
    article: str = "7000001",
    **overrides: Any,
) -> SilverUgapExportFacture:
    values: dict[str, Any] = dict(
        source="ugap/f.xlsx",
        source_idx=source_idx,
        onglet="Dinum 2025",
        numero_commande_ugap=numero,
        code_article_ugap=article,
        jour_creation_commande_ugap=date(2025, 4, 10),
        jour_paiement_commande_ugap=date(2025, 11, 6),
        univers_clients_ugap="ETABLISSEMENTS PUBLICS",
        code_donneur_d_ordre="80000002",
        ministere="M.CUL",
        part_nom_1_organ="MUSEE ORSAY",
        siren="180092447",
        code_gm="33.01.04",
        designation_gm="Services téléphonie fixe",
        marche_numero="616024",
        code_lot="LOT/001",
        designation_du_lot="Désignation lot",
        designation_titulaire_marche="FOURNISSEUR",
        siren_titulaire_1="343059564",
        type_entreprise_titulaire_1="Grande Entreprise",
        article_numero_vue_adv="Article 1",
        texte_adv_ligne_1="Texte 1",
        ce_ht=Decimal("100"),
        tva=Decimal("20"),
        ce_ttc=Decimal("120"),
        qte_article_commandee=Decimal("2"),
        montant_facture_ht=Decimal("100"),
    )
    values.update(overrides)
    return SilverUgapExportFacture(**values)


def gold_line(
    id_cpro: str = "cpro-1",
    line_id: str = "00010",
    item_reference: str = "7000001",
    **overrides: Any,
) -> GoldCproExportFactureLigne:
    values: dict[str, Any] = dict(
        id_cpro=id_cpro,
        source="facture-xml",
        xml_schema="UBL-Invoice-2",
        line_id=line_id,
        item_name="Article",
        item_description="Description",
        item_reference=item_reference,
        quantity=Decimal("1"),
        quantity_unit_code="",
        unit_price=Decimal("100"),
        line_amount_excl_tax=Decimal("100"),
        line_amount_incl_tax=Decimal("120"),
        line_amount_vat=Decimal("20"),
        currency="EUR",
    )
    values.update(overrides)
    return GoldCproExportFactureLigne(**values)


def run_window(
    ugap_lines: list[SilverUgapExportFacture],
    id_cpros_by_commande: dict[str, list[str]],
    gold_lines: list[GoldCproExportFactureLigne],
) -> tuple[list[GoldUgapLigne], list[GoldFournisseurInFine]]:
    """Reproduit l'ordre de lecture du stream (ORDER BY source, source_idx)."""
    ordered = sorted(ugap_lines, key=lambda line: (line.source, line.source_idx))
    gold_by_id: dict[str, list[GoldCproExportFactureLigne]] = {}
    for line in gold_lines:
        gold_by_id.setdefault(line.id_cpro, []).append(line)
    results = list(match_ugap_window(ordered, id_cpros_by_commande, gold_by_id))
    suivi = [s for s, _ in results]
    enrichment = [e for _, e in results if e is not None]
    return suivi, enrichment


def test_normalize_reference():
    assert normalize_reference(None) is None
    assert normalize_reference("  ") is None
    assert normalize_reference(" 5650607 ") == "5650607"
    assert normalize_reference("005650607") == "5650607"
    assert normalize_reference("0") == "0"
    assert normalize_reference("ABC/001") == "ABC/001"


def test_extract_numero_commande_ugap():
    assert extract_numero_commande_ugap(None) is None
    assert extract_numero_commande_ugap("") is None
    assert extract_numero_commande_ugap("abc") is None
    assert extract_numero_commande_ugap("0900000001-0080000002") == "900000001"
    assert extract_numero_commande_ugap("900000001-80000002") == "900000001"


def test_resolve_fournisseur_in_fine_cases():
    line = silver_ugap_line(
        titulaire_rang_2="TITULAIRE 2",
        constructeur_article="CONSTRUCTEUR",
        siren_titulaire_2="111111111",
    )
    assert resolve_fournisseur_in_fine(line) == ("TITULAIRE 2", "111111111")

    line = silver_ugap_line(
        titulaire_rang_2="TITULAIRE 2",
        constructeur_article="CONSTRUCTEUR",
    )
    assert resolve_fournisseur_in_fine(line) == ("TITULAIRE 2", None)

    line = silver_ugap_line(constructeur_article="CONSTRUCTEUR")
    assert resolve_fournisseur_in_fine(line) == ("CONSTRUCTEUR", None)

    line = silver_ugap_line()
    assert resolve_fournisseur_in_fine(line) == ("FOURNISSEUR", "343059564")

    line = silver_ugap_line(designation_titulaire_marche="", siren_titulaire_1="")
    assert resolve_fournisseur_in_fine(line) == (None, None)


def test_build_ugap_ligne():
    line = silver_ugap_line(source_idx="11_2025_dinum_3", numero="A9", article="Y9")

    suivi = build_ugap_ligne(line, "ligne_absente", id_cpro="cpro-1")

    assert suivi.source == "ugap/f.xlsx"
    assert suivi.source_idx == "11_2025_dinum_3"
    assert suivi.id_cpro == "cpro-1"
    assert suivi.numero_commande_ugap == "A9"
    assert suivi.line_id == ""
    assert suivi.article_numero == "Y9"
    assert suivi.status == "ligne_absente"
    assert suivi.status_details is None

    suivi = build_ugap_ligne(line, "matched", id_cpro="cpro-1", line_id="00010")

    assert suivi.line_id == "00010"
    assert suivi.status == "matched"


def test_match_ugap_window_requires_xml_metadata():
    suivi, enrichment = run_window(
        [silver_ugap_line(numero="900000001", article="7000001")],
        {},
        [gold_line(id_cpro="cpro-1", line_id="00010", item_reference="7000001")],
    )

    assert enrichment == []
    assert [(row.status, row.id_cpro) for row in suivi] == [("facture_inconnue", None)]


def test_match_ugap_window_enriches_matched_gold_line():
    suivi, enrichment = run_window(
        [silver_ugap_line(numero="900000001", article="7000001")],
        {"900000001": ["cpro-1"]},
        [gold_line(id_cpro="cpro-1", line_id="00010", item_reference="7000001")],
    )

    assert len(enrichment) == 1
    assert enrichment[0].id_cpro == "cpro-1"
    assert enrichment[0].line_id == "00010"
    assert enrichment[0].fournisseur_in_fine_designation == "FOURNISSEUR"
    assert enrichment[0].fournisseur_in_fine_siren == "343059564"
    assert len(suivi) == 1
    assert (suivi[0].numero_commande_ugap, suivi[0].status, suivi[0].id_cpro, suivi[0].line_id) == (
        "900000001",
        "matched",
        "cpro-1",
        "00010",
    )


def test_match_ugap_window_normalizes_references():
    suivi, enrichment = run_window(
        [silver_ugap_line(numero="00900000001", article="0007000001")],
        {"900000001": ["cpro-1"]},
        [gold_line(id_cpro="cpro-1", line_id="00010", item_reference="000000000007000001")],
    )

    assert enrichment[0].fournisseur_in_fine_siren == "343059564"
    assert [row.status for row in suivi] == ["matched"]


def test_match_ugap_window_enriches_all_commande_factures():
    suivi, enrichment = run_window(
        [silver_ugap_line(numero="900000001", article="7000001")],
        {"900000001": ["cpro-a", "cpro-b"]},
        [
            gold_line(id_cpro="cpro-b", line_id="00010", item_reference="7000001"),
            gold_line(id_cpro="cpro-a", line_id="00010", item_reference="7000001"),
        ],
    )

    assert {(row.id_cpro, row.fournisseur_in_fine_siren) for row in enrichment} == {
        ("cpro-a", "343059564"),
        ("cpro-b", "343059564"),
    }
    assert [(row.status, row.id_cpro, row.line_id) for row in suivi] == [
        ("matched", "cpro-a", "00010"),
        ("matched", "cpro-b", "00010"),
    ]


def test_match_ugap_window_flags_ligne_absente():
    suivi, enrichment = run_window(
        [silver_ugap_line(numero="900000001", article="7000001")],
        {"900000001": ["cpro-a", "cpro-b"]},
        [
            gold_line(id_cpro="cpro-a", line_id="00010", item_reference="9999999"),
            gold_line(id_cpro="cpro-b", line_id="00010", item_reference="8888888"),
        ],
    )

    assert enrichment == []
    assert len(suivi) == 1
    assert (suivi[0].status, suivi[0].id_cpro, suivi[0].line_id, suivi[0].status_details) == (
        "ligne_absente",
        "cpro-a",
        "",
        "article absent des 2 factures de la commande",
    )


def test_match_ugap_window_flags_facture_inconnue():
    suivi, enrichment = run_window(
        [silver_ugap_line(numero="999999999", article="7000001")],
        {"900000001": ["cpro-1"]},
        [],
    )

    assert enrichment == []
    assert len(suivi) == 1
    assert (suivi[0].numero_commande_ugap, suivi[0].status, suivi[0].id_cpro) == (
        "999999999",
        "facture_inconnue",
        None,
    )


def test_match_ugap_window_matches_only_relevant_gold_lines():
    suivi, enrichment = run_window(
        [silver_ugap_line(numero="900000001", article="7000001")],
        {"900000001": ["cpro-1"]},
        [
            gold_line(id_cpro="cpro-1", line_id="00010", item_reference="1111111"),
            gold_line(id_cpro="cpro-1", line_id="00020", item_reference="7000001"),
            gold_line(id_cpro="cpro-1", line_id="00030", item_reference="2222222"),
        ],
    )

    assert [(row.line_id, row.fournisseur_in_fine_siren) for row in enrichment] == [("00020", "343059564")]
    assert [(row.status, row.line_id) for row in suivi] == [("matched", "00020")]


def test_match_ugap_window_yields_enrichment_in_stream_order():
    suivi, enrichment = run_window(
        [
            silver_ugap_line(
                source="ugap/b.xlsx",
                source_idx="1",
                numero="900000001",
                article="7000001",
                designation_titulaire_marche="B",
                siren_titulaire_1="222222222",
            ),
            silver_ugap_line(
                source="ugap/a.xlsx",
                source_idx="2",
                numero="900000001",
                article="7000001",
                designation_titulaire_marche="A",
                siren_titulaire_1="111111111",
            ),
        ],
        {"900000001": ["cpro-1"]},
        [gold_line(id_cpro="cpro-1", line_id="00010", item_reference="7000001")],
    )

    assert [row.fournisseur_in_fine_designation for row in enrichment] == ["A", "B"]
    assert [(row.status, row.source) for row in suivi] == [("matched", "ugap/a.xlsx"), ("matched", "ugap/b.xlsx")]


def test_match_ugap_window_without_export_lines_keeps_no_enrichment():
    suivi, enrichment = run_window(
        [],
        {"900000001": ["cpro-1"]},
        [gold_line(id_cpro="cpro-1"), gold_line(id_cpro="cpro-1", line_id="00020")],
    )

    assert enrichment == []
    assert suivi == []


_UGAP_TABLES = (
    "gesec_facture",
    SILVER_FACTURE_DEFAULT_TABLE_NAME,
    SILVER_FACTURE_XML_FACTURE_TABLE_NAME,
    SILVER_FACTURE_XML_LIGNE_TABLE_NAME,
    SILVER_FACTUR_X_LIGNE_TABLE_NAME,
    SILVER_PDF_LIGNE_TABLE_NAME,
    SILVER_UGAP_DEFAULT_TABLE_NAME,
    TABLE_NAME,
    CHECK_TABLE_NAME,
    UGAP_LIGNE_TABLE_NAME,
    FOURNISSEUR_IN_FINE_TABLE_NAME,
)

_FACTURE_DDL = """
CREATE TABLE gesec_facture (
    identifiant_chorus_pro TEXT PRIMARY KEY,
    mt_ht NUMERIC,
    mt_ttc NUMERIC,
    montant_tva NUMERIC
)
"""


@pytest.fixture
def ugap_tables() -> Iterator[None]:
    connection = psycopg.connect(get_data_database_url())
    with connection.cursor() as cur:
        for table in _UGAP_TABLES:
            cur.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(table)))
        cur.execute(_FACTURE_DDL)
        cur.execute("INSERT INTO gesec_facture VALUES ('cpro-1', 100, 120, 20), ('cpro-2', 100, 120, 20)")
    connection.commit()
    connection.close()
    yield
    connection = psycopg.connect(get_data_database_url())
    with connection.cursor() as cur:
        for table in _UGAP_TABLES:
            cur.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(table)))
    connection.commit()
    connection.close()


def _populate_ugap_sources() -> None:
    with (
        TableWriter(SILVER_FACTUR_X_LIGNE_TABLE_NAME, SilverCproExportFacturXLigne),
        TableWriter(SILVER_PDF_LIGNE_TABLE_NAME, SilverExtractPdfLigne),
        TableWriter(SILVER_FACTURE_DEFAULT_TABLE_NAME, SilverCproExportFacture) as writer,
    ):
        writer.add_all(
            [
                silver_facture(numero="900000002", id_cpro="cpro-1"),
                silver_facture(numero="900000003", id_cpro="cpro-2", fournisseur_identifiant="123456789"),
            ]
        )
    with TableWriter(SILVER_FACTURE_XML_FACTURE_TABLE_NAME, SilverCproExportFactureXmlFacture) as writer:
        writer.add_all(
            [
                silver_facture_xml(id_cpro="cpro-1", delivery_id="0900000001-0080000002"),
                silver_facture_xml(id_cpro="cpro-2", delivery_id="0900000002-0080000002"),
            ]
        )
    with TableWriter(SILVER_FACTURE_XML_LIGNE_TABLE_NAME, SilverCproExportFactureXmlLigne) as writer:
        writer.add_all(
            [
                silver_xml_ligne(id_cpro="cpro-1", line_id="00010", item_reference="7000001"),
                silver_xml_ligne(id_cpro="cpro-1", line_id="00020", item_reference="9999999"),
                silver_xml_ligne(id_cpro="cpro-2", line_id="00010", item_reference="7000001"),
            ]
        )
    with TableWriter(TABLE_NAME, GoldCproExportFactureLigne) as writer:
        writer.add_all(
            [
                gold_line(id_cpro="cpro-1", line_id="00010", item_reference="7000001"),
                gold_line(id_cpro="cpro-1", line_id="00020", item_reference="9999999"),
                gold_line(id_cpro="cpro-2", line_id="00010", item_reference="7000001"),
            ]
        )


@pytest.mark.django_db(transaction=True, databases="__all__")
def test_iter_ugap_matches_streams_by_window(ugap_tables: None) -> None:
    _populate_ugap_sources()
    ugap_lines = [
        silver_ugap_line(source="ugap/a.xlsx", source_idx="1", numero="900000001", article="7000001"),
        silver_ugap_line(source="ugap/a.xlsx", source_idx="2", numero="900000001", article="8888888"),
        silver_ugap_line(source="ugap/b.xlsx", source_idx="1", numero="555555555", article="7000001"),
    ]
    with TableWriter(SILVER_UGAP_DEFAULT_TABLE_NAME, SilverUgapExportFacture) as writer:
        writer.add_all(ugap_lines)

    results = list(iter_ugap_matches(batch_size=1))

    suivi = [s for s, _ in results]
    assert [(row.source, row.source_idx, row.status, row.id_cpro, row.line_id) for row in suivi] == [
        ("ugap/a.xlsx", "1", "matched", "cpro-1", "00010"),
        ("ugap/a.xlsx", "2", "ligne_absente", "cpro-1", ""),
        ("ugap/b.xlsx", "1", "facture_inconnue", None, ""),
    ]
    enrichment = [e for _, e in results if e is not None]
    assert [(row.id_cpro, row.line_id) for row in enrichment] == [("cpro-1", "00010")]
    assert suivi[1].status_details == "article absent des 1 factures de la commande"


@pytest.mark.django_db(transaction=True, databases="__all__")
def test_process_to_gold_ugap_last_match_wins(ugap_tables: None) -> None:
    _populate_ugap_sources()
    with TableWriter(SILVER_UGAP_DEFAULT_TABLE_NAME, SilverUgapExportFacture) as writer:
        writer.add_all(
            [
                silver_ugap_line(
                    source="ugap/b.xlsx",
                    source_idx="1",
                    numero="900000001",
                    article="7000001",
                    designation_titulaire_marche="B",
                    siren_titulaire_1="222222222",
                ),
                silver_ugap_line(
                    source="ugap/a.xlsx",
                    source_idx="2",
                    numero="900000001",
                    article="7000001",
                    designation_titulaire_marche="A",
                    siren_titulaire_1="111111111",
                ),
            ]
        )

    process_to_gold()

    suivi = sorted(load_rows_from_table(UGAP_LIGNE_TABLE_NAME, GoldUgapLigne), key=lambda r: (r.source, r.source_idx))
    assert [(row.status, row.source, row.id_cpro, row.line_id) for row in suivi] == [
        ("matched", "ugap/a.xlsx", "cpro-1", "00010"),
        ("matched", "ugap/b.xlsx", "cpro-1", "00010"),
    ]
    enrichment = load_rows_from_table(FOURNISSEUR_IN_FINE_TABLE_NAME, GoldFournisseurInFine)
    assert len(enrichment) == 1
    assert enrichment[0].fournisseur_in_fine_designation == "B"
    assert enrichment[0].fournisseur_in_fine_siren == "222222222"
