"""MGS cover mapping adapted from the original avdanyu-viewer crawler."""
import re

MGS_MAKER_SLUG = {
    '200GANA': 'nanpatv', '259LUXU': 'luxutv', '261ARA': 'ara', '277DCV': 'documentv',
    '278GGEN': 'gets', '296CPDE': 'zokusei', '300MAAN': 'prestigepremium', '300MIUM': 'prestigepremium',
    '300NTK': 'prestigepremium', '326AID': 'kurofune', '326CAN': 'kurofune', '326DEN': 'kurofune',
    '326EVA': 'kurofune', '326GCP': 'kurofune', '326HGP': 'kurofune', '326IED': 'kurofune',
    '326INK': 'kurofune', '326INS': 'kurofune', '326JKK': 'kurofune', '326KJN': 'kurofune',
    '326KJO': 'kurofune', '326KNTR': 'kurofune', '326KURO': 'kurofune', '326MASS': 'kurofune',
    '326MCC': 'kurofune', '326MTP': 'kurofune', '326NKR': 'kurofune', '326ONS': 'kurofune',
    '326OPA': 'kurofune', '326PAPA': 'kurofune', '326PIZ': 'kurofune', '326PSZ': 'kurofune',
    '326SCP': 'kurofune', '326SPB': 'kurofune', '326SPOR': 'kurofune', '326URA': 'kurofune',
    '326URF': 'kurofune', '326ZAK': 'kurofune', '332NAMA': 'namanamanet', '336DTT': 'kanbi',
    '336KBI': 'kanbi', '345SIMM': 'shiroutomanman', '348NTR': 'ntrnet', '353HEN': 'hentaisamurai',
    '383REIW': 'reiwashirouto', '390JAC': 'jackson', '390JNT': 'jackson', '407KAG': 'kurokage',
    '428SUKE': 'sukekiyo', '430MMH': 'shiroutolovetube', '435MFC': 'moonforce', '436HLM': 'haremtv',
    '451HHH': 'uratalknouratalk', '459TEN': 'diego', '476MLA': 'manmanland', '483SGK': 'hamechan',
    '485GCB': 'goodbyecherryboy', '499NDH': 'nanpadehamehame', '502SEI': 'seikyouiku',
    '812MMC': 'momoco', '892OERO': 'kyantamaseisouin', '908JDH': 'jdhamehame',
    'ABF': 'prestige', 'ABP': 'prestige', 'ABS': 'prestige', 'ABW': 'prestige',
    'AKA': 'prestige', 'AOI': 'prestige', 'BGN': 'prestige', 'CHN': 'prestige', 'DIC': 'prestige',
    'DLV': 'prestige', 'DOCP': 'doc', 'EVO': 'prestige', 'FIG': 'prestige', 'KDS': 'doc',
    'MAS': 'prestige', 'PXH': 'prestige', 'SAD': 'prestige', 'SGA': 'prestige', 'SIRO': 'shirouto',
    'SRS': 'prestige', 'TUS': 'prestige', 'WPS': 'prestige', 'YRH': 'prestige', 'YRZ': 'prestige',
}

def guess_mgs_cover(code):
    if not code:
        return ''
    m = re.match(r'^([A-Za-z0-9]+)-(\d+)$', str(code).strip())
    if not m:
        return ''
    prefix = m.group(1).upper()
    num = m.group(2)
    slug = MGS_MAKER_SLUG.get(prefix)
    if not slug:
        return ''
    pre_low = prefix.lower()
    return f'https://image.mgstage.com/images/{slug}/{pre_low}/{num}/pb_e_{pre_low}-{num}.jpg'
