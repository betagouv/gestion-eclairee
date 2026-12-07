import logging
import re
from collections.abc import Iterator, Sequence
from itertools import batched
from typing import Optional

from sqlalchemy import text

from gesec.data.pipeline.db import (
    DEFAULT_BATCH_SIZE,
    TableWriter,
    create_engine,
    execute_sql,
    iter_rows_from_table,
)
from gesec.data.pipeline.layer_2_silver.cpro_export_factur_x_ligne import (
    DEFAULT_TABLE_NAME as SILVER_FACTUR_X_LIGNE_DEFAULT_TABLE_NAME,
)
from gesec.data.pipeline.layer_2_silver.cpro_export_facture_xml_facture import (
    DEFAULT_TABLE_NAME as SILVER_FACTURE_XML_FACTURE_DEFAULT_TABLE_NAME,
)
from gesec.data.pipeline.layer_2_silver.cpro_export_facture_xml_ligne import (
    DEFAULT_TABLE_NAME as SILVER_FACTURE_XML_LIGNE_DEFAULT_TABLE_NAME,
)
from gesec.data.pipeline.layer_2_silver.cpro_export_factures import (
    DEFAULT_TABLE_NAME as SILVER_FACTURE_DEFAULT_TABLE_NAME,
)
from gesec.data.pipeline.layer_2_silver.schemas import (
    SilverCproExportFactureXmlLigne,
    SilverCproExportFacturXLigne,
    SilverUgapExportFacture,
)
from gesec.data.pipeline.layer_2_silver.ugap_export_factures import (
    DEFAULT_TABLE_NAME as SILVER_UGAP_DEFAULT_TABLE_NAME,
)
from gesec.data.pipeline.layer_3_gold import extract_pdf
from gesec.data.pipeline.layer_3_gold.constants import UGAP_SIREN
from gesec.data.pipeline.layer_3_gold.schemas import (
    GoldCproExportFactureLigne,
    GoldExtractPdfCheck,
    GoldFournisseurInFine,
    GoldUgapLigne,
    UgapLigneStatus,
)

logger = logging.getLogger(__name__)

TABLE_NAME = "gesec_facture_ligne"
UGAP_LIGNE_TABLE_NAME = "gesec_facture_ugap_ligne"
FOURNISSEUR_IN_FINE_TABLE_NAME = "gesec_facture_ligne_fournisseur_in_fine"

INDEXES: list[tuple[str, str]] = [("gesec_facture_ligne_id_cpro", "(id_cpro)")]

RE_IDENTIFIANT_LIVRAISON = re.compile(r"^(\d+)-\d+$")


def load_xml_id_cpros(table_name: str) -> set[str]:
    rows = execute_sql(text(f"SELECT DISTINCT id_cpro FROM {table_name}"))
    return {row[0] for row in rows}


def transform_to_gold(
    factur_x_table_name: str = SILVER_FACTUR_X_LIGNE_DEFAULT_TABLE_NAME,
    facture_xml_table_name: str = SILVER_FACTURE_XML_LIGNE_DEFAULT_TABLE_NAME,
    batch_size: int = DEFAULT_BATCH_SIZE,
    pdf_check_writer: TableWriter | None = None,
) -> Iterator[GoldCproExportFactureLigne]:
    """Prend en priorité les lignes de facture XML, puis celles de factur-x.

    Itère les lignes silver une à une, sans charger les tables entières. Le set
    des `id_cpro` couverts par le XML est conservé en mémoire pour exclure les
    factures déjà traitées côté Factur-X. `pdf_check_writer`, si fourni, reçoit
    le check de cohérence de chaque facture extraite en PDF.
    """

    xml_id_cpros = load_xml_id_cpros(facture_xml_table_name)
    covered_ids = set(xml_id_cpros)

    for line in iter_rows_from_table(facture_xml_table_name, SilverCproExportFactureXmlLigne, batch_size=batch_size):
        yield GoldCproExportFactureLigne(**line.model_dump(), source="facture-xml")

    for line in iter_rows_from_table(factur_x_table_name, SilverCproExportFacturXLigne, batch_size=batch_size):
        if line.id_cpro not in xml_id_cpros:
            covered_ids.add(line.id_cpro)
            yield GoldCproExportFactureLigne(**line.model_dump(), source="factur-x")

    yield from extract_pdf.transform_to_gold(
        covered_ids=covered_ids, batch_size=batch_size, check_writer=pdf_check_writer
    )


def normalize_reference(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    value = value.strip()
    if not value:
        return None
    if value.isdigit():
        value = value.lstrip("0") or "0"
    return value


def extract_numero_commande_ugap(delivery_id: Optional[str]) -> Optional[str]:
    if delivery_id is None:
        return None
    match = RE_IDENTIFIANT_LIVRAISON.match(delivery_id)
    if match is None:
        logger.warning(f"Identifiant de livraison non conforme: {delivery_id!r}")
        return None
    return normalize_reference(match.group(1))


def resolve_fournisseur_in_fine(line: SilverUgapExportFacture) -> tuple[Optional[str], Optional[str]]:
    if line.titulaire_rang_2:
        return line.titulaire_rang_2, line.siren_titulaire_2 or None
    if line.constructeur_article:
        return line.constructeur_article, None
    return line.designation_titulaire_marche or None, line.siren_titulaire_1 or None


def build_ugap_ligne(
    ugap_line: SilverUgapExportFacture,
    status: UgapLigneStatus,
    id_cpro: Optional[str] = None,
    line_id: str = "",
    status_details: Optional[str] = None,
) -> GoldUgapLigne:
    return GoldUgapLigne(
        source=ugap_line.source,
        source_idx=ugap_line.source_idx,
        id_cpro=id_cpro,
        numero_commande_ugap=ugap_line.numero_commande_ugap,
        line_id=line_id,
        article_numero=ugap_line.code_article_ugap,
        status=status,
        status_details=status_details,
    )


def build_ugap_commande_mapping(
    silver_facture_table_name: str,
    silver_facture_xml_facture_table_name: str,
) -> dict[str, list[str]]:
    """Correspondance commande UGAP -> factures, pré-filtrée en SQL sur le SIREN UGAP.

    La commande est lue dans le delivery_id XML (préfixe avant `-`).
    """
    rows = execute_sql(
        text(
            f"SELECT x.id_cpro, x.delivery_id FROM {silver_facture_xml_facture_table_name} x "
            f"JOIN {silver_facture_table_name} c ON c.identifiant_chorus_pro = x.id_cpro "
            f"WHERE starts_with(c.fournisseur_identifiant, :ugap_siren)"
        ).bindparams(ugap_siren=UGAP_SIREN)
    )
    id_cpros_by_commande: dict[str, set[str]] = {}
    for row in rows:
        commande = extract_numero_commande_ugap(row.delivery_id)
        if commande is None:
            continue
        id_cpros_by_commande.setdefault(commande, set()).add(row.id_cpro)
    return {commande: sorted(id_cpros) for commande, id_cpros in id_cpros_by_commande.items()}


def load_gold_lines_for_ids(
    id_cpros: Sequence[str], gold_table_name: str = TABLE_NAME
) -> dict[str, list[GoldCproExportFactureLigne]]:
    """Lignes gold des factures données, groupées par id_cpro (index id_cpro)."""
    if not id_cpros:
        return {}
    rows = execute_sql(
        text(f"SELECT * FROM {gold_table_name} WHERE id_cpro = ANY(:ids)"),
        {"ids": list(id_cpros)},
    )
    gold_lines_by_id_cpro: dict[str, list[GoldCproExportFactureLigne]] = {}
    for row in rows:
        line = GoldCproExportFactureLigne(**row._asdict())
        gold_lines_by_id_cpro.setdefault(line.id_cpro, []).append(line)
    return gold_lines_by_id_cpro


def match_ugap_window(
    ugap_lines: Sequence[SilverUgapExportFacture],
    id_cpros_by_commande: dict[str, list[str]],
    gold_lines_by_id_cpro: dict[str, list[GoldCproExportFactureLigne]],
) -> Iterator[tuple[GoldUgapLigne, Optional[GoldFournisseurInFine]]]:
    """Rapproche une fenêtre de lignes UGAP (dans l'ordre de lecture) avec les lignes gold.

    La commande est comparée à `numero_commande_ugap` normalisé, l'article à
    `item_reference` normalisé. Chaque correspondance produit une ligne de suivi
    `matched` et un enrichissement `fournisseur_in_fine` ; sans correspondance :
    `ligne_absente` (première facture de la commande) ou `facture_inconnue`.
    """
    for ugap_line in ugap_lines:
        commande = normalize_reference(ugap_line.numero_commande_ugap)
        article = normalize_reference(ugap_line.code_article_ugap)
        id_cpros = id_cpros_by_commande.get(commande) if commande is not None else None
        if not id_cpros:
            yield build_ugap_ligne(ugap_line, "facture_inconnue"), None
            continue

        found = False
        for id_cpro in id_cpros:
            for gold_line in gold_lines_by_id_cpro.get(id_cpro, []):
                if normalize_reference(gold_line.item_reference) != article:
                    continue
                found = True
                designation, siren = resolve_fournisseur_in_fine(ugap_line)
                yield (
                    build_ugap_ligne(ugap_line, "matched", id_cpro=id_cpro, line_id=gold_line.line_id),
                    GoldFournisseurInFine(
                        id_cpro=id_cpro,
                        line_id=gold_line.line_id,
                        fournisseur_in_fine_designation=designation,
                        fournisseur_in_fine_siren=siren,
                    ),
                )
        if not found:
            yield (
                build_ugap_ligne(
                    ugap_line,
                    "ligne_absente",
                    id_cpro=id_cpros[0],
                    status_details=f"article absent des {len(id_cpros)} factures de la commande",
                ),
                None,
            )


def iter_ugap_matches(
    silver_ugap_table_name: str = SILVER_UGAP_DEFAULT_TABLE_NAME,
    silver_facture_xml_facture_table_name: str = SILVER_FACTURE_XML_FACTURE_DEFAULT_TABLE_NAME,
    silver_facture_table_name: str = SILVER_FACTURE_DEFAULT_TABLE_NAME,
    gold_table_name: str = TABLE_NAME,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> Iterator[tuple[GoldUgapLigne, Optional[GoldFournisseurInFine]]]:
    """Itère le rapprochement UGAP par fenêtres bornées, sans charger de table entière.

    Les lignes UGAP sont lues triées par (source, source_idx) en collation C, comme
    le faisait le tri Python, pour que le dernier gagnant de l'enrichissement ne
    dépende pas de la collation de la base ; par fenêtre de `batch_size` lignes,
    seules les lignes gold des commandes de la fenêtre sont chargées.

    Yields des candidats : un même `(id_cpro, line_id)` peut apparaître plusieurs
    fois, et l'enrichissement peut être vide. Charge à l'appelant de dédupliquer
    (dernier gagnant) et de filtrer les enrichissements vides.
    """
    id_cpros_by_commande = build_ugap_commande_mapping(silver_facture_table_name, silver_facture_xml_facture_table_name)
    query = f'SELECT * FROM {silver_ugap_table_name} ORDER BY source COLLATE "C", source_idx COLLATE "C"'
    ugap_lines = iter_rows_from_table(
        silver_ugap_table_name, SilverUgapExportFacture, batch_size=batch_size, query=query
    )
    for window in batched(ugap_lines, batch_size):
        commandes = {normalize_reference(line.numero_commande_ugap) for line in window}
        id_cpros = sorted(
            {
                id_cpro
                for commande in commandes
                if commande is not None
                for id_cpro in id_cpros_by_commande.get(commande, [])
            }
        )
        gold_lines_by_id_cpro = load_gold_lines_for_ids(id_cpros, gold_table_name)
        yield from match_ugap_window(window, id_cpros_by_commande, gold_lines_by_id_cpro)


def process_to_gold(
    silver_factur_x_table_name: str = SILVER_FACTUR_X_LIGNE_DEFAULT_TABLE_NAME,
    silver_facture_xml_table_name: str = SILVER_FACTURE_XML_LIGNE_DEFAULT_TABLE_NAME,
    silver_facture_table_name: str = SILVER_FACTURE_DEFAULT_TABLE_NAME,
    silver_ugap_table_name: str = SILVER_UGAP_DEFAULT_TABLE_NAME,
    silver_facture_xml_facture_table_name: str = SILVER_FACTURE_XML_FACTURE_DEFAULT_TABLE_NAME,
) -> None:
    with (
        TableWriter(TABLE_NAME, GoldCproExportFactureLigne) as gold_writer,
        TableWriter(extract_pdf.CHECK_TABLE_NAME, GoldExtractPdfCheck) as check_writer,
    ):
        gold_writer.add_all(
            transform_to_gold(
                factur_x_table_name=silver_factur_x_table_name,
                facture_xml_table_name=silver_facture_xml_table_name,
                pdf_check_writer=check_writer,
            )
        )
    logger.info(f"Saved {gold_writer.written} rows in {TABLE_NAME}")
    logger.info(f"Saved {check_writer.written} rows in {extract_pdf.CHECK_TABLE_NAME}")

    with create_engine().begin() as conn:
        for index_name, columns in INDEXES:
            conn.execute(text(f"CREATE INDEX IF NOT EXISTS {index_name} ON {TABLE_NAME} {columns}"))

    enrichment: dict[tuple[str, str], GoldFournisseurInFine] = {}
    with TableWriter(UGAP_LIGNE_TABLE_NAME, GoldUgapLigne) as suivi_writer:
        for suivi, enr in iter_ugap_matches(
            silver_ugap_table_name=silver_ugap_table_name,
            silver_facture_xml_facture_table_name=silver_facture_xml_facture_table_name,
            silver_facture_table_name=silver_facture_table_name,
        ):
            suivi_writer.add(suivi)
            if enr is not None:
                enrichment[(enr.id_cpro, enr.line_id)] = enr

    with TableWriter(FOURNISSEUR_IN_FINE_TABLE_NAME, GoldFournisseurInFine) as enrichment_writer:
        for enr in enrichment.values():
            if enr.fournisseur_in_fine_designation is not None or enr.fournisseur_in_fine_siren is not None:
                enrichment_writer.add(enr)
    logger.info(
        f"Rapprochement UGAP: {suivi_writer.written} lignes de suivi, "
        f"{enrichment_writer.written} lignes d'enrichissement"
    )
