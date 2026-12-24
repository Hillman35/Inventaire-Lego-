"""Liste d'achat pour BrickLink.

BrickLink n'ouvre pas ses paniers aux autres sites : son API sert aux vendeurs. Il accepte en revanche une
« Wanted List » en XML, collée sur sa page d'import, d'où il remplit lui-même les paniers.
"""
import re
from xml.sax.saxutils import escape

UPLOAD = "https://www.bricklink.com/v2/wanted/upload.page"
ANY_COLOR = (9999, -1)

# Numéro de couleur Rebrickable : numéro BrickLink. Une couleur absente est signalée, jamais devinée.
COLORS = {int(a): int(b) for a, b in (pair.split("=") for pair in """
0=11 1=7 2=6 3=39 4=5 5=47 6=8 7=9 8=10 9=62 10=36 11=40 12=25 13=23 14=3 15=1 17=38 18=33 19=2 20=44 21=46 22=24 23=109 25=4
26=71 27=34 28=69 29=104 30=157 31=154 32=77 33=14 34=20 35=108 36=17 40=13 41=15 42=16 43=113 45=50 46=19 47=12 52=51 54=121
57=18 60=57 61=52 62=64 63=82 64=122 68=96 69=93 70=88 71=86 72=85 73=42 74=37 75=116 76=117 77=56 78=90 79=60 80=67 81=70
82=65 84=150 85=89 86=91 89=97 92=28 100=26 110=43 112=73 114=100 115=76 117=101 120=35 125=32 129=102 132=111 133=151 134=84
135=66 137=78 142=61 143=74 148=77 150=119 151=99 158=158 178=81 179=95 182=98 183=83 191=110 212=105 216=27 226=103 230=107
232=87 236=114 272=63 288=80 294=118 297=115 308=120 313=72 320=59 321=153 322=156 323=152 326=155 334=21 335=58 351=94 366=29
373=54 378=48 379=55 383=22 450=106 462=31 484=68 503=49 1000=159 1002=163 1003=162 1004=164 1007=227 1012=160 1013=123 1014=124
1015=125 1016=126 1017=127 1018=128 1019=131 1020=134 1021=132 1022=133 1023=129 1024=130 1025=135 1026=136 1027=137 1028=138
1029=139 1030=141 1031=140 1032=142 1033=146 1034=143 1035=144 1036=145 1037=147 1038=148 1039=149 1040=210 1041=211 1042=212
1043=213 1044=214 1045=215 1046=216 1047=217 1048=218 1049=219 1050=220 1052=222 1053=223 1054=224 1055=228 1056=229 1057=226
1058=221 1059=230 1060=233 1061=232 1062=236 1063=249 1065=235 1066=161 1067=225 1068=231 1069=252 1070=254 1071=253 1072=255
1073=244 1074=247 1077=248 1084=238 1085=239 1089=241 1092=250 1093=246 1094=234 1118=41 1136=167 1137=169 1138=168 1139=170
1140=165 1141=166""".split())}
FROM_BRICKLINK = {code: color for color, code in COLORS.items()}


def sticker_sheet(name):
    sheet = re.match(r"Sticker Sheet for Set (\w+)-1\b", name)
    return sheet.group(1) + "stk01" if sheet else ""


def part_code(num, name, known):
    """Numéro BrickLink d'une pièce, ou "" s'il n'est pas sûr. `known` vient de l'API Rebrickable."""
    if known:
        return known
    # Les pièces imprimées ont d'autres numéros chez BrickLink ; les pièces simples ont les mêmes, à de rares exceptions près.
    return sticker_sheet(name) or (num if re.fullmatch(r"\d+[a-z]?", num) else "")


def wanted_list(lines):
    """`lines` : (numéro, couleur BrickLink, quantité), en réunissant les doublons."""
    total = {}
    for code, color, quantity in lines:
        total[(code, color)] = total.get((code, color), 0) + quantity
    return "<INVENTORY>\n%s\n</INVENTORY>" % "\n".join(
        "<ITEM><ITEMTYPE>P</ITEMTYPE><ITEMID>%s</ITEMID><COLOR>%d</COLOR><MINQTY>%d</MINQTY></ITEM>" % (escape(code), color, quantity)
        for (code, color), quantity in total.items())
