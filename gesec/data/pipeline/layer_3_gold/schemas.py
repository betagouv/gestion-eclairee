from datetime import date
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel


class GoldFacture(BaseModel):
    """Facture de la couche Gold (1 ligne par identifiant_chorus_pro).

    `id` reproduit l'ordre d'insertion, utilisé comme tie-break déterministe
    lorsque plusieurs factures partagent le même `numero`.
    """

    id: int

    # Source tracking
    source: str
    source_idx: int

    # Identification
    identifiant_chorus_pro: str
    numero: str
    objet_facture: Optional[str] = None

    # Dates
    date_etat_courant: Optional[date] = None
    date_modification: date

    # Montants
    mt_ht: Decimal
    mt_ttc: Decimal
    montant_tva: Decimal
    montant_a_payer: Decimal
    montant_ttc_avant_remise: Optional[Decimal] = None
    montant_remise_globale_ttc: Optional[Decimal] = None

    # Fournisseur
    fournisseur_type_d_identifiant: str
    fournisseur_identifiant: str
    fournisseur_designation: str

    # Destinataire
    destinataire_code_service: str
    destinataire_service: str

    # Autres champs
    devise_de_la_facture: str
    numero_du_bon_de_commande: str
    numero_de_marche: str
    gm: Optional[str] = None
    gm_list: Optional[list[str]] = None
    gm_multi: Optional[bool] = None
    ministere: str


class GoldCproExportFactureLigne(BaseModel):
    id_cpro: str
    source: str
    xml_schema: Optional[str] = None
    line_id: str
    item_name: str
    item_description: str
    item_reference: Optional[str]
    quantity: Optional[Decimal] = None
    quantity_unit_code: str
    unit_price: Optional[Decimal] = None
    line_amount_excl_tax: Decimal
    line_amount_incl_tax: Decimal
    line_amount_vat: Decimal
    currency: str


ExtractPdfCheckStatus = Literal["ok", "rejected"]

ExtractPdfRejetMotif = Literal[
    "en-tête absent",
    "montants incomplets",
    "HT + TVA != TTC ligne",
    "totaux hors tolérance",
]


class GoldExtractPdfCheck(BaseModel):
    """Résultat du check de cohérence d'une facture extraite en PDF, persisté au gold.

    Une ligne par facture PDF vue par `gold.facture_ligne` : `ok` quand les lignes
    sont insérées, `rejected` avec le `motif` sinon.
    """

    id_cpro: str
    status: ExtractPdfCheckStatus
    motif: Optional[ExtractPdfRejetMotif] = None


class GoldFournisseurInFine(BaseModel):
    id_cpro: str
    line_id: str
    fournisseur_in_fine_designation: Optional[str] = None
    fournisseur_in_fine_siren: Optional[str] = None


UgapLigneStatus = Literal["matched", "ligne_absente", "facture_inconnue"]


class GoldUgapLigne(BaseModel):
    source: str
    source_idx: str
    id_cpro: Optional[str] = None
    numero_commande_ugap: str
    line_id: str = ""
    article_numero: str
    status: UgapLigneStatus
    status_details: Optional[str] = None


class FactureLigne(BaseModel):
    nom: str
    description: str
    reference: Optional[str]
    quantite: float
    quantite_code_unitaire: Optional[str]
    prix_unitaire: Optional[float]
    montant_ttc: Optional[float]
    montant_ht: Optional[float]
    montant_tva: Optional[float]


class Facture(BaseModel):
    reference: str
    date_emission: date
    date_echeance: Optional[date]
    numero_engagement: Optional[str]
    numero_marche: Optional[str]
    numero_bon_de_commande: Optional[str]
    code_devise_facture: str

    emetteur_nom: str
    emetteur_adresse: Optional[str]
    emetteur_numero_immatriculation: Optional[str]
    emetteur_numero_tva: Optional[str]
    emetteur_code_naf: Optional[str]

    destinataire_num: str
    destinataire_adresse: Optional[str]
    destinataire_numero_immatriculation: Optional[str]
    destinataire_numero_tva: Optional[str]
    destinataire_code_service: Optional[str]

    montant_ht: float
    montant_ttc: float
    montant_tva: float
    montant_ttc_avant_remise: Optional[float]
    montant_remise_globale_ttc: Optional[float]

    lignes: list[FactureLigne]
