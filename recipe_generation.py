from datetime import datetime
import functools
import hashlib
import json
import os
import logging
import re
import time

import ai
import config
import secure
import provider_runtime
import recommendation_rotation as rotation
import spoonacular
import store
import themealdb
from recipe_state import _leftover_recent
from fridge_model import _fridge_available, _fridge_cat, _fridge_clean_name, _fridge_migrate
from ui.constants import CUISINE_EMOJI

TZ = config.TZ
_log = logging.getLogger(__name__)


def _themealdb_sources(meal_type, *, ingredients="", limit=10, avoid=()):
    """Внешняя база не должна блокировать готовку при ошибке или неполном ответе."""
    try:
        return themealdb.source_recipes(
            meal_type, ingredients=ingredients, limit=limit, avoid=avoid,
        )
    except Exception as error:
        _log.warning("TheMealDB sources unavailable: %s", type(error).__name__)
        return []


# Выбранная кухня → название кухни Spoonacular и метки area у источников.
_SPOONACULAR_CUISINES = {
    "italian": "Italian", "japanese": "Japanese", "thai": "Thai", "mexican": "Mexican",
    "indian": "Indian", "chinese": "Chinese", "french": "French", "russian": "Eastern European",
}
_SOURCE_AREAS = {
    "russian": ("russian", "eastern european", "ukrainian"),
}
# Коды кухни в ответе модели, которые подходят под выбор.
_CUISINE_GROUPS = {
    "russian": {"russian", "eastern_european"},
}


# Что действительно едят дома в стране на этот приём пищи: (название, пояснение).
# Ориентир для модели и запасное меню дня без AI — «Итальянский завтрак» не должен
# превращаться в пицца-фриттату.
TYPICAL_DISHES = {
    "italian": {
        "breakfast": (("Crostata", "песочный пирог с джемом"), ("Ciambellone", "домашний кекс к кофе"),
                      ("Fette biscottate", "хрустящие хлебцы с джемом и caffellatte"),
                      ("Biscotti", "печенье к кофе с молоком"), ("Yogurt con frutta", "йогурт с фруктами и мёдом")),
        "lunch": (("Pasta carbonara", "паста с яйцом, сыром и гуанчале"),
                  ("Pasta al pomodoro", "паста с томатами и базиликом"),
                  ("Aglio e olio", "спагетти с чесноком, маслом и чили"),
                  ("Risotto", "сливочный рис с бульоном и пармезаном"),
                  ("Minestrone", "густой овощной суп"), ("Pasta e fagioli", "суп с пастой и фасолью")),
        "dinner": (("Lasagna", "запечённые листы пасты с рагу и бешамелем"),
                   ("Pollo alla cacciatora", "курица, тушённая с томатами и травами"),
                   ("Melanzane alla parmigiana", "запечённые баклажаны с томатами и сыром"),
                   ("Pizza fatta in casa", "домашняя пицца"), ("Saltimbocca", "телятина с шалфеем и ветчиной")),
    },
    "japanese": {
        "breakfast": (("Японский завтрак", "рис, мисо-суп и тамагояки"),
                      ("Онигири", "рисовые треугольники с начинкой"), ("Оякодон", "рис с курицей и яйцом")),
        "lunch": (("Рамен", "лапша в насыщенном бульоне"), ("Удон", "толстая лапша в лёгком бульоне"),
                  ("Гёдза", "жареные пельмени"), ("Кацудон", "рис со свиной котлетой и яйцом"),
                  ("Якисоба", "жареная лапша с овощами")),
        "dinner": (("Тонкацу", "свиная котлета в панко с капустой"), ("Якитори", "куриные шашлычки на гриле"),
                   ("Темпура", "овощи и креветки в лёгком кляре"),
                   ("Курица терияки", "курица в сладко-солёном соусе с рисом"),
                   ("Агэдаси тофу", "жареный тофу в лёгком бульоне даси")),
    },
    "thai": {
        "breakfast": (("Джок", "рисовая каша с имбирём"), ("Као том", "рисовый суп с курицей"),
                      ("Као пад", "жареный рис с яйцом")),
        "lunch": (("Пад-тай", "жареная рисовая лапша с арахисом"), ("Том-ям", "кисло-острый суп"),
                  ("Пад кра пао", "мясо с базиликом и рисом")),
        "dinner": (("Зелёное карри", "карри на кокосовом молоке"), ("Массаман", "мягкое карри с картофелем"),
                   ("Том кха", "кокосовый суп с курицей"), ("Сом-там", "салат из зелёной папайи")),
    },
    "mexican": {
        "breakfast": (("Huevos rancheros", "яичница на тортилье с соусом сальса"),
                      ("Huevos a la mexicana", "яйца с томатами, луком и чили"),
                      ("Chilaquiles", "тортильи в соусе с сыром"), ("Molletes", "булочки с фасолью и сыром")),
        "lunch": (("Tacos", "тортильи с мясом и сальсой"), ("Enchiladas", "запечённые тортильи в соусе"),
                  ("Sopa de tortilla", "томатный суп с тортильей"), ("Pozole", "суп с кукурузой и мясом")),
        "dinner": (("Quesadillas", "тортильи с сыром"), ("Tostadas", "хрустящие тортильи с гуакамоле"),
                   ("Mole", "мясо в соусе из чили и шоколада"), ("Chiles rellenos", "фаршированный перец")),
    },
    "indian": {
        "breakfast": (("Масала доса", "рисовый блин с картофелем"), ("Поха", "рисовые хлопья с овощами"),
                      ("Упма", "манка со специями и овощами"), ("Алу паратха", "лепёшка с картофелем")),
        "lunch": (("Дал", "чечевица со специями и рисом"), ("Чана масала", "нут в пряном соусе"),
                  ("Палак панир", "шпинат с сыром панир"), ("Бирьяни", "рис со специями и мясом")),
        "dinner": (("Баттер чикен", "курица в сливочно-томатном соусе"), ("Куриное карри", "курица в пряном соусе"),
                   ("Алу гоби", "картофель с цветной капустой"), ("Самоса", "пирожки с пряной начинкой")),
    },
    "chinese": {
        "breakfast": (("Конджи", "рисовая каша с добавками"), ("Баоцзы", "паровые булочки с начинкой"),
                      ("Цзяньбин", "блин с яйцом и соусом")),
        "lunch": (("Даньдань-мянь", "острая лапша с фаршем"), ("Жареная лапша", "лапша с овощами и мясом"),
                  ("Жареный рис", "рис с яйцом и овощами"), ("Цзяоцзы", "пельмени")),
        "dinner": (("Мапо-тофу", "тофу в остром соусе с фаршем"), ("Курица гунбао", "курица с арахисом и чили"),
                   ("Свинина в кисло-сладком соусе", "хрустящая свинина"),
                   ("Утка по-пекински", "запечённая утка с блинчиками"),
                   ("Баклажаны юйсян", "баклажаны в пряном чесночном соусе")),
    },
    "turkish": {
        "breakfast": (("Менемен", "яйца с томатами и перцем"), ("Кахвалты", "сыр, оливки, томаты, яйца и симит"),
                      ("Чылбыр", "яйца пашот на йогурте с маслом")),
        "lunch": (("Мерджимек чорбасы", "чечевичный суп"), ("Пиде", "лодочка из теста с начинкой"),
                  ("Лахмаджун", "тонкая лепёшка с фаршем"), ("Кёфте", "мясные котлетки")),
        "dinner": (("Кебаб", "мясо на гриле с лепёшкой"), ("Имам баялды", "баклажаны с овощами"),
                   ("Долма", "фаршированные листья и овощи"), ("Мезе", "набор закусок")),
    },
    "french": {
        "breakfast": (("Croissant", "круассаны с маслом и джемом"), ("Tartine", "багет с маслом и джемом"),
                      ("Pain perdu", "французские гренки"), ("Crêpes", "тонкие блины")),
        "lunch": (("Soupe à l'oignon", "луковый суп с сырной гренкой"), ("Quiche lorraine", "открытый пирог с беконом"),
                  ("Croque-monsieur", "горячий сэндвич с ветчиной и сыром"), ("Salade niçoise", "салат с тунцом")),
        "dinner": (("Ratatouille", "тушёные овощи прованса"), ("Bœuf bourguignon", "говядина в красном вине"),
                   ("Poulet rôti", "запечённая курица"), ("Gratin dauphinois", "картофельный гратен")),
    },
    "russian": {
        "breakfast": (("Сырники", "творожные оладьи со сметаной"), ("Блины", "тонкие блины с начинкой"),
                      ("Гречневая каша", "гречка с маслом или молоком"), ("Овсяная каша", "овсянка с ягодами")),
        "lunch": (("Борщ", "свекольный суп со сметаной"), ("Щи", "суп из капусты"),
                  ("Солянка", "густой суп с копчёностями"), ("Уха", "рыбный суп")),
        "dinner": (("Котлеты с пюре", "домашние котлеты и картофельное пюре"),
                   ("Голубцы", "капустные листья с мясом и рисом"),
                   ("Бефстроганов", "говядина в сметанном соусе"), ("Пельмени", "домашние пельмени со сметаной"),
                   ("Гречка с грибами", "гречка с жареными грибами и луком")),
    },
    "georgian": {
        "breakfast": (("Хачапури по-аджарски", "лодочка с сыром и яйцом"),
                      ("Чвиштари", "кукурузные лепёшки с сыром"), ("Эрбокверцх", "яичница с помидорами и зеленью")),
        "lunch": (("Харчо", "густой суп с говядиной и рисом"), ("Хинкали", "сочные пельмени с бульоном"),
                  ("Лобио", "фасоль с орехами и зеленью"), ("Чихиртма", "куриный суп с яйцом")),
        "dinner": (("Чахохбили", "курица, тушённая с томатами и зеленью"), ("Чашушули", "острая тушёная говядина"),
                   ("Оджахури", "жареный картофель с мясом"), ("Пхали", "закуска из овощей с орехами")),
    },
}


# Ещё традиционные блюда: запасной список не кончается за пару дней, меню кухни чередуется.
_MORE_TYPICAL_DISHES = {
    "italian": {
        "breakfast": (("Cornetto", "итальянский круассан с кремом"), ("Maritozzi", "сдобные булочки со сливками"),
                      ("Frittata", "итальянский омлет с овощами"), ("Pane e Nutella", "хлеб с ореховой пастой"),
                      ("Bomboloni", "пончики с заварным кремом"), ("Torta di mele", "яблочный пирог"),
                      ("Ricotta e miele", "рикотта с мёдом и орехами")),
        "lunch": (("Spaghetti alle vongole", "спагетти с моллюсками"), ("Penne all'arrabbiata", "паста в остром томатном соусе"),
                  ("Gnocchi al pesto", "картофельные ньокки с песто"), ("Cacio e pepe", "паста с сыром и перцем"),
                  ("Ribollita", "тосканский суп с хлебом и капустой"), ("Panzanella", "салат с хлебом и томатами"),
                  ("Tortellini in brodo", "тортеллини в бульоне")),
        "dinner": (("Ossobuco", "тушёная телячья голень"), ("Polpette al sugo", "фрикадельки в томатном соусе"),
                   ("Pollo al limone", "курица с лимоном"), ("Branzino al forno", "запечённый сибас"),
                   ("Involtini", "мясные рулетики"), ("Risotto ai funghi", "ризотто с грибами"),
                   ("Peperonata", "тушёный сладкий перец")),
    },
    "japanese": {
        "breakfast": (("Тамаго кэ гохан", "рис с сырым яйцом и соевым соусом"), ("Мисо-суп с тофу", "суп с тофу и вакаме"),
                      ("Тамагояки", "японский омлет-рулет"), ("Сякэ гохан", "рис с жареным лососем"),
                      ("Натто с рисом", "ферментированные бобы с рисом"), ("Окаю", "японская рисовая каша"),
                      ("Японские сэндвичи", "сэндо с яйцом")),
        "lunch": (("Соба", "гречневая лапша"), ("Карэ райсу", "японское карри с рисом"),
                  ("Гюдон", "рис с говядиной и луком"), ("Окономияки", "капустная лепёшка с соусом"),
                  ("Тэндон", "рис с темпурой"), ("Тякхан", "жареный рис по-японски"),
                  ("Омурайсу", "омлет с жареным рисом")),
        "dinner": (("Сукияки", "говядина с овощами в сладком бульоне"), ("Сябу-сябу", "мясо в горячем бульоне"),
                   ("Караагэ", "жареная курица по-японски"), ("Лосось терияки", "лосось в соусе терияки"),
                   ("Нику-дзяга", "тушёное мясо с картофелем"), ("Саба мисо-ни", "скумбрия, тушёная в мисо"),
                   ("Гёза набэ", "горшочек с пельменями и овощами")),
    },
    "thai": {
        "breakfast": (("Пат тонг ко", "тайские пончики с соевым молоком"), ("Кай джиао", "тайский омлет с рисом"),
                      ("Као ниао мамуанг", "клейкий рис с манго"), ("Му пинг", "свиные шашлычки с клейким рисом"),
                      ("Као кай джиао", "рис с пышным омлетом"), ("Тайские роти", "лепёшки с бананом"),
                      ("Ба ми нам", "лапша в бульоне")),
        "lunch": (("Пад си ю", "широкая лапша с соевым соусом"), ("Као пад кунг", "жареный рис с креветками"),
                  ("Кхао сой", "лапша в карри-бульоне"), ("Лаап", "острый салат с фаршем и травами"),
                  ("Кай пад мед мамуанг", "курица с кешью"), ("Пад пак бунг", "жареный водный шпинат"),
                  ("Куай тиао", "суп с рисовой лапшой")),
        "dinner": (("Красное карри", "карри с говядиной на кокосовом молоке"), ("Панэнг", "густое карри с курицей"),
                   ("Пла ну манао", "рыба на пару с лаймом"), ("Кай янг", "курица на гриле"),
                   ("Том сэп", "острый суп с рёбрышками"), ("Ям вун сен", "салат со стеклянной лапшой"),
                   ("Пад пет", "острое жаркое с карри-пастой")),
    },
    "mexican": {
        "breakfast": (("Huevos divorciados", "яйца с двумя сальсами"), ("Burrito de desayuno", "буррито с яйцом и фасолью"),
                      ("Tamales", "кукурузное тесто с начинкой на пару"), ("Atole", "тёплый кукурузный напиток"),
                      ("Pan dulce", "мексиканская сладкая выпечка"), ("Enfrijoladas", "тортильи в соусе из фасоли"),
                      ("Machaca con huevo", "яйца с вяленой говядиной")),
        "lunch": (("Burritos", "большая тортилья с начинкой"), ("Tortas", "мексиканский сэндвич"),
                  ("Caldo de pollo", "куриный суп с овощами"), ("Sopes", "кукурузные лепёшки с начинкой"),
                  ("Flautas", "хрустящие рулетики из тортильи"), ("Arroz a la mexicana", "томатный рис с овощами"),
                  ("Ceviche", "рыба в соке лайма")),
        "dinner": (("Fajitas", "мясо с перцем на сковороде"), ("Tacos al pastor", "тако со свининой и ананасом"),
                   ("Cochinita pibil", "томлёная свинина с ачиоте"), ("Carne asada", "говядина на гриле"),
                   ("Tinga de pollo", "курица в соусе чипотле"), ("Picadillo", "фарш с овощами"),
                   ("Albóndigas", "фрикадельки в томатном соусе")),
    },
    "indian": {
        "breakfast": (("Идли с самбаром", "рисовые паровые лепёшки с супом"), ("Пури бхаджи", "жареные лепёшки с картофелем"),
                      ("Утапам", "толстый рисовый блин с овощами"), ("Бесан чила", "блин из нутовой муки"),
                      ("Ваада", "чечевичные пончики"), ("Панир паратха", "лепёшка с сыром панир"),
                      ("Масала омлет", "омлет со специями")),
        "lunch": (("Раджма чавал", "красная фасоль с рисом"), ("Самбар с рисом", "овощной суп с чечевицей"),
                  ("Алу матар", "картофель с горошком"), ("Кади пакора", "йогуртовый соус с оладьями"),
                  ("Пулао", "рис с овощами и специями"), ("Дал макхани", "сливочная чёрная чечевица"),
                  ("Байнган бхарта", "печёные баклажаны со специями")),
        "dinner": (("Курица тандури", "курица в йогурте и специях"), ("Роган джош", "баранина в пряном соусе"),
                   ("Малай кофта", "овощные шарики в сливочном соусе"), ("Корма", "мягкое карри с орехами"),
                   ("Панир тикка", "сыр панир на гриле"), ("Рыбное карри", "рыба в кокосовом карри"),
                   ("Кима матар", "фарш с горошком")),
    },
    "chinese": {
        "breakfast": (("Ютяо с соевым молоком", "жареные палочки из теста"), ("Шаобин", "кунжутная лепёшка"),
                      ("Чаоэр яйца", "яйца в чае"), ("Цзянь бао", "жареные булочки с мясом"),
                      ("Хуньтунь", "суп с вонтонами"), ("Мантоу", "паровые булочки"),
                      ("Лапша с яйцом", "лапша в лёгком бульоне с яйцом")),
        "lunch": (("Говяжья лапша", "лапша в говяжьем бульоне"), ("Чжацзян мянь", "лапша с соусом из бобов"),
                  ("Томаты с яйцом", "жареные томаты с яйцом и рисом"), ("Вонтоны", "пельмени в бульоне"),
                  ("Чоу мейн", "жареная лапша с курицей"), ("Сяолунбао", "пельмени с бульоном внутри"),
                  ("Кисло-острый суп", "суп с тофу и грибами")),
        "dinner": (("Хуэйгожоу", "дважды приготовленная свинина"), ("Говядина с брокколи", "жареная говядина с брокколи"),
                   ("Рыба на пару", "рыба с имбирём и зелёным луком"), ("Хунсяо жоу", "свинина, тушённая в соевом соусе"),
                   ("Курица с кешью", "жареная курица с орехами"), ("Ма-по баклажаны", "баклажаны с фаршем"),
                   ("Жареные бобы", "стручковая фасоль с чесноком")),
    },
    "turkish": {
        "breakfast": (("Симит", "бублик с кунжутом"), ("Сучуклу юмурта", "яичница с колбасой суджук"),
                      ("Бёрек", "слоёный пирог с сыром"), ("Гёзлеме", "лепёшка с начинкой"),
                      ("Каймак с мёдом", "сливки с мёдом и хлебом"),
                      ("Пачанга бёрек", "хрустящие трубочки с сыром")),
        "lunch": (("Эзогелин чорбасы", "суп с чечевицей и булгуром"), ("Тавук шиш", "куриные шашлычки"),
                  ("Кумпир", "печёный картофель с начинками"), ("Мантыи", "турецкие пельмени с йогуртом"),
                  ("Пилав", "рис с вермишелью"), ("Чобан салатасы", "пастуший салат"),
                  ("Ишкембе чорбасы", "наваристый суп")),
        "dinner": (("Искендер-кебаб", "мясо на лепёшке с йогуртом"), ("Карныярык", "баклажаны с фаршем"),
                   ("Хюнкяр бейенди", "мясо на пюре из баклажанов"), ("Тас-кебаб", "тушёное мясо с овощами"),
                   ("Балык экмек", "рыба в хлебе"), ("Адана-кебаб", "острый кебаб из фарша"),
                   ("Етли нохут", "нут с мясом")),
    },
    "french": {
        "breakfast": (("Pain au chocolat", "слойка с шоколадом"), ("Omelette aux fines herbes", "омлет с травами"),
                      ("Brioche", "сдобная булочка с джемом"), ("Œufs cocotte", "яйца, запечённые в сливках"),
                      ("Madeleines", "бисквитное печенье"), ("Fromage blanc aux fruits", "творожный сыр с фруктами"),
                      ("Chausson aux pommes", "слойка с яблоком")),
        "lunch": (("Croque-madame", "горячий сэндвич с яйцом"), ("Bouillabaisse", "марсельский рыбный суп"),
                  ("Galette complète", "гречневый блин с ветчиной, сыром и яйцом"), ("Salade lyonnaise", "салат с беконом и яйцом"),
                  ("Velouté de potiron", "тыквенный крем-суп"), ("Pissaladière", "луковый пирог с анчоусами"),
                  ("Steak frites", "стейк с картофелем фри")),
        "dinner": (("Coq au vin", "курица в вине"), ("Blanquette de veau", "телятина в сливочном соусе"),
                   ("Confit de canard", "утиная ножка конфи"), ("Hachis parmentier", "запеканка из фарша и пюре"),
                   ("Moules marinières", "мидии в белом вине"), ("Pot-au-feu", "говядина, тушённая с овощами"),
                   ("Cassoulet", "фасоль с мясом и колбасками")),
    },
    "russian": {
        "breakfast": (("Манная каша", "манка на молоке с маслом"), ("Оладьи", "пышные оладьи со сметаной"),
                      ("Яичница с ветчиной", "глазунья с ветчиной и хлебом"), ("Творог со сметаной", "творог с ягодами"),
                      ("Пшённая каша", "пшено с тыквой"), ("Омлет", "пышный омлет на молоке"),
                      ("Бутерброды с икрой", "хлеб с маслом и икрой"), ("Запеканка творожная", "творожная запеканка")),
        "lunch": (("Рассольник", "суп с солёными огурцами и перловкой"), ("Окрошка", "холодный суп на квасе"),
                  ("Куриная лапша", "домашний суп с лапшой"), ("Гороховый суп", "суп с копчёностями"),
                  ("Грибной суп", "суп из лесных грибов"), ("Свекольник", "холодный свекольный суп"),
                  ("Пирожки с капустой", "печёные пирожки")),
        "dinner": (("Плов", "рис с мясом и морковью"), ("Жаркое в горшочке", "мясо с картофелем"),
                   ("Курица с картошкой", "запечённая курица с картофелем"), ("Тефтели", "мясные шарики в соусе"),
                   ("Рыба под маринадом", "рыба с морковью и луком"), ("Макароны по-флотски", "макароны с фаршем"),
                   ("Вареники", "вареники с картошкой или творогом"), ("Зразы", "картофельные котлеты с начинкой")),
    },
    "georgian": {
        "breakfast": (("Имеретинский хачапури", "круглая лепёшка с сыром"), ("Мчади", "кукурузные лепёшки"),
                      ("Гоми", "кукурузная каша с сыром"), ("Хачапури по-мегрельски", "лепёшка с сыром сверху"),
                      ("Ачма", "слоёный пирог с сыром"), ("Кубдари", "лепёшка с мясом"),
                      ("Сыр сулугуни с зеленью", "сыр, зелень, хлеб")),
        "lunch": (("Шкмерули", "курица в чесночно-сливочном соусе"), ("Чанахи", "баранина с овощами в горшочке"),
                  ("Чакапули", "баранина с тархуном и ткемали"), ("Аджапсандали", "овощное рагу"),
                  ("Мцвади", "шашлык по-грузински"), ("Купаты", "жареные колбаски"),
                  ("Лобиани", "лепёшка с фасолью")),
        "dinner": (("Сациви", "курица в ореховом соусе"), ("Чкмерули", "цыплёнок в сливочно-чесночном соусе"),
                   ("Цыплёнок табака", "жареный цыплёнок под прессом"), ("Кучмачи", "тушёные потроха с орехами"),
                   ("Баклажаны с орехами", "рулетики из баклажанов"), ("Оджахури со свининой", "свинина с картофелем"),
                   ("Чашушули с телятиной", "телятина в остром томатном соусе")),
    },
}
# Супы кухонь — только ориентир модели для «Из моих продуктов → Суп» (не запасное меню дня): без примеров модель чаще ошибалась кухней, и выходил «Овощной суп».
_TYPICAL_SOUPS = {
    "italian": (("Minestrone", "густой овощной суп с пастой"), ("Pasta e fagioli", "суп с фасолью и пастой"),
                ("Stracciatella", "бульон с яйцом и пармезаном"), ("Ribollita", "тосканский суп с хлебом и капустой")),
    "japanese": (("Мисо-суп", "суп на пасте мисо с тофу и вакаме"), ("Тондзиру", "мисо-суп со свининой и овощами"),
                 ("Рамен", "лапша в насыщенном бульоне"), ("Удон-суп", "толстая лапша в бульоне даси")),
    "thai": (("Том ям", "кисло-острый суп с креветками"), ("Том кха гай", "курица в кокосовом бульоне"),
             ("Кенг джут", "прозрачный суп с тофу и фаршем")),
    "mexican": (("Sopa de tortilla", "томатный суп с хрустящей тортильей"), ("Pozole", "суп с кукурузой и свининой"),
                ("Caldo de pollo", "куриный бульон с овощами")),
    "indian": (("Дал", "густой суп из чечевицы со специями"), ("Расам", "кисло-пряный томатный суп"),
               ("Муллигатони", "чечевичный суп с карри")),
    "chinese": (("Суп с яичными хлопьями", "бульон с яйцом и кукурузой"), ("Кисло-острый суп", "суп с тофу и грибами"),
                ("Суп с вонтонами", "бульон с пельменями")),
    "turkish": (("Мерджимек чорбасы", "чечевичный суп"), ("Эзогелин", "суп из чечевицы с булгуром"),
                ("Яйла чорбасы", "йогуртовый суп с рисом и мятой")),
    "french": (("Soupe à l'oignon", "луковый суп с сырной гренкой"), ("Potage Parmentier", "суп-пюре из картофеля и лука-порея"),
               ("Velouté de potiron", "тыквенный крем-суп"), ("Bouillabaisse", "марсельский рыбный суп"),
               ("Vichyssoise", "холодный суп из лука-порея и картофеля")),
    "russian": (("Борщ", "свекольный суп со сметаной"), ("Щи", "капустный суп"), ("Солянка", "суп с копчёностями и оливками"),
                ("Рассольник", "суп с солёными огурцами и перловкой")),
    "georgian": (("Харчо", "говяжий суп с рисом и ткемали"), ("Чихиртма", "куриный суп с яйцом"),
                 ("Шечамандви", "кисломолочный суп с зеленью")),
}
TYPICAL_DISHES = {
    cuisine: {meal: (*dishes, *_MORE_TYPICAL_DISHES.get(cuisine, {}).get(meal, ()))
              for meal, dishes in by_meal.items()}
    for cuisine, by_meal in TYPICAL_DISHES.items()
}


class CuisineUnavailable(ValueError):
    """Рецепт выбранной кухни не собрался (ИИ недоступен или ошибся кухней), а рецепта этой кухни в месяце нет:
    чужую кухню («Овощной суп · Международная кухня») вместо выбранной не показываем."""
FOOD_AI_BUDGET = 14  # рецепт и меню дня: ИИ ждём до 14 с (действие Кухни — 15 с), а не 8 с живого окна
BREAKFAST_MINUTES = 10  # завтрак — максимально лёгкий: не дольше 10 минут
# Завтраки — только быстрые (до BREAKFAST_MINUTES): без теста, выпечки и долгой варки; выпечку из списков выше
# (кростата, бомболони, блины, хачапури…) на завтрак больше не предлагаем.
QUICK_BREAKFASTS = {
    "italian": (("Fette biscottate", "хлебцы с джемом и caffellatte"), ("Yogurt con frutta", "йогурт с фруктами и мёдом"),
                ("Ricotta e miele", "рикотта с мёдом и орехами"), ("Bruschetta al pomodoro", "тост с томатами и базиликом"),
                ("Uova strapazzate", "яичница-болтунья на сливочном масле"), ("Pane e Nutella", "хлеб с ореховой пастой"),
                ("Toast prosciutto e formaggio", "горячий тост с ветчиной и сыром")),
    "japanese": (("Тамаго кэ гохан", "рис с яйцом и соевым соусом"), ("Онигири", "рисовые треугольники в нори"),
                 ("Натто с рисом", "ферментированные соевые бобы с рисом"), ("Хияякко", "холодный тофу с соевым соусом"),
                 ("Тамаго сандо", "сэндвич с яичным салатом"), ("Сякэ гохан", "рис с солёным лососем")),
    "thai": (("Кай джиао", "тайский омлет с рисом"), ("Кай дао с рисом", "яичница с хрустящими краями"),
             ("Кай джиао му саб", "омлет с фаршем"), ("Фрукты с прик клуа", "фрукты с солью, сахаром и чили"),
             ("Тост с кокосовым джемом", "тост с кайей и кофе")),
    "mexican": (("Huevos a la mexicana", "яйца с томатами, луком и чили"), ("Quesadilla de queso", "тортилья с сыром"),
                ("Huevos con chorizo", "яйца с колбаской чоризо"), ("Tacos de huevo", "тако с яичницей"),
                ("Huevos rancheros", "яичница на тортилье с сальсой"), ("Molletes", "булка с фасолью и сыром")),
    "indian": (("Масала омлет", "омлет с луком, чили и кинзой"), ("Анда бхурджи", "пряная яичница-болтунья"),
               ("Бесан чила", "блинчики из нутовой муки"), ("Масала тост", "тост с пряным картофелем"),
               ("Манго ласси", "йогуртовый напиток с манго")),
    "chinese": (("Помидоры с яйцом", "яйца, жаренные с томатами"), ("Чао фань", "рис, жаренный с яйцом"),
                ("Цзидань бин", "яичная лепёшка с зелёным луком"), ("Паровое яйцо", "нежный яичный пудинг"),
                ("Цзяньбин", "блинчик с яйцом и соусом")),
    "turkish": (("Менемен", "яйца с томатами и перцем"), ("Сучуклу юмурта", "яичница с колбасой суджук"),
                ("Кахвалты", "сыр, оливки, томаты, огурцы и хлеб"), ("Каймак с мёдом", "сливки с мёдом и хлебом"),
                ("Симит с сыром", "бублик с кунжутом и белым сыром"), ("Чылбыр", "яйца-пашот на йогурте")),
    "french": (("Tartine", "багет с маслом и джемом"), ("Omelette aux fines herbes", "омлет с травами"),
               ("Œufs brouillés", "нежная яичница-болтунья"), ("Fromage blanc aux fruits", "творожный сыр с фруктами"),
               ("Croque-monsieur", "горячий сэндвич с ветчиной и сыром"), ("Croissant", "круассан из пекарни с кофе")),
    "russian": (("Овсяная каша", "овсянка на молоке с ягодами"), ("Манная каша", "манка на молоке с маслом"),
                ("Яичница с ветчиной", "глазунья с ветчиной"), ("Омлет", "пышный омлет на молоке"),
                ("Творог со сметаной", "творог со сметаной и мёдом"), ("Гренки с яйцом", "жареный хлеб в яйце"),
                ("Бутерброды с сыром", "хлеб с маслом и сыром")),
    "georgian": (("Эрбокверцхи", "яичница на сливочном масле"), ("Мацони с мёдом", "кисломолочный йогурт с мёдом"),
                 ("Сулугуни с зеленью", "сыр, зелень и свежий хлеб"), ("Яичница с томатами", "яйца с томатами и кинзой"),
                 ("Лаваш с сыром", "горячий лаваш с сулугуни")),
}
for _cuisine, _dishes in QUICK_BREAKFASTS.items():
    TYPICAL_DISHES.setdefault(_cuisine, {})["breakfast"] = _dishes

def typical_dish_line(cuisine, meal) -> str:
    """«Crostata (песочный пирог с джемом), …» для подсказки модели."""
    dishes = _TYPICAL_SOUPS.get(cuisine, ()) if meal == "soup" else (TYPICAL_DISHES.get(cuisine) or {}).get(meal, ())
    return ", ".join(f"{name} ({note})" for name, note in dishes)


def _typical_dish_rule(cuisine, meal) -> str:
    label = next((label for key, label in _cuisine_options() if key == cuisine), cuisine).split(" ", 1)[-1]
    meal_label = _HOME_MEAL_LABELS.get(meal, "этот приём пищи")
    examples = typical_dish_line(cuisine, meal)
    rule = (
        f"\nПользователь выбрал кухню: {label}. Нужен рецепт одного типичного блюда, которое в этой "
        f"стране действительно готовят дома на {meal_label}; не фьюжн, не «{label.lower()}» версия чужого "
        f"блюда и не случайная комбинация. Поле cuisine — «{cuisine}» или конкретная страна этой кухни."
    )
    if examples:
        rule += (f" Типичные варианты: {examples}. Выбери одно из них или столь же традиционное; "
                 "образец из базы используй, только если это такое блюдо. Название — оригинальное и по-русски.")
    return rule


def cuisine_matches(code, chosen) -> bool:
    """Подходит ли кухня рецепта под разовый выбор пользователя (пусто — любая)."""
    return not chosen or str(code or "") in _CUISINE_GROUPS.get(chosen, {chosen})


def _source_in_cuisine(source, chosen) -> bool:
    area = str(source.get("area") or "").casefold()
    return any(marker in area for marker in _SOURCE_AREAS.get(chosen, (chosen.replace("_", " "),)))


def _recipe_sources_for_cuisine(meal_type, *, ingredients="", limit=10, avoid=(), cuisine=""):
    """Источники только выбранной кухни: чужие не подсовываем модели как образец."""
    sources = []
    if config.SPOONACULAR_API_KEY and cuisine in _SPOONACULAR_CUISINES:
        try:
            sources = spoonacular.source_recipes(
                meal_type, ingredients=ingredients, limit=limit, avoid=avoid,
                cuisine=_SPOONACULAR_CUISINES[cuisine],
            )
        except Exception as error:
            _log.warning("Spoonacular cuisine sources unavailable: %s", type(error).__name__)
    if not sources:
        sources = _recipe_sources(meal_type, ingredients=ingredients, limit=limit, avoid=avoid)
    return [source for source in sources if _source_in_cuisine(source, cuisine)]


def _recipe_sources(meal_type, *, ingredients="", limit=10, avoid=()):
    """Spoonacular is primary; TheMealDB keeps Cooking available as a fallback."""
    preferred = provider_runtime.selected_provider("spoonacular")
    if preferred == "themealdb":
        fallback_sources = _themealdb_sources(
            meal_type, ingredients=ingredients, limit=limit, avoid=avoid,
        )
        if fallback_sources:
            return fallback_sources
    if config.SPOONACULAR_API_KEY:
        try:
            sources = spoonacular.source_recipes(
                meal_type, ingredients=ingredients, limit=limit, avoid=avoid,
            )
        except Exception as error:
            _log.warning("Spoonacular sources unavailable: %s", type(error).__name__)
            sources = []
        if sources:
            return sources
    fallback_sources = _themealdb_sources(
        meal_type, ingredients=ingredients, limit=limit, avoid=avoid,
    )
    if fallback_sources:
        provider_runtime.activate_fallback("spoonacular", "themealdb", reason="request")
    return fallback_sources


def _recipe_source_name(sources) -> str:
    first = next((item for item in (sources or []) if isinstance(item, dict)), {})
    return "Spoonacular" if first.get("source_provider") == "spoonacular" else "TheMealDB"


# Сколько рецептов-образцов и сколько текста инструкции уходит в запрос к AI:
# главный расход токенов раздела. Остальные источники остаются для запасных карточек.
PROMPT_SOURCES = 3
PROMPT_INSTRUCTIONS_CHARS = 600


def _recipe_source_prompt_block(sources, limit=PROMPT_SOURCES) -> str:
    provider = _recipe_source_name(sources)
    compact = []
    for source in (sources or [])[:limit]:
        ingredients = []
        for item in source.get("ingredients") or []:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            measure = item.get("measure")
            if not measure:
                measure = " ".join(
                    str(part) for part in (item.get("amount"), item.get("unit"))
                    if part not in (None, "")
                )
            ingredients.append(
                " ".join(part for part in (str(measure or ""), str(item.get("name") or "")) if part).strip()
            )
        instructions = source.get("instructions") or ""
        if isinstance(instructions, list):
            instructions = " ".join(str(item) for item in instructions if str(item).strip())
        compact.append({
            "source_recipe_id": source.get("id", ""),
            "name": source.get("name", ""),
            "category": source.get("category", ""),
            "area": source.get("area", ""),
            "ingredients": ingredients,
            "instructions": str(instructions)[:PROMPT_INSTRUCTIONS_CHARS],
            "ready_minutes": source.get("ready_minutes"),
            "used_ingredient_count": source.get("used_ingredient_count"),
            "missed_ingredient_count": source.get("missed_ingredient_count"),
        })
    if not compact:
        return ""
    source_json = json.dumps(compact, ensure_ascii=False, separators=(",", ":"))
    return (
        f"\n{provider} — единственный источник базовых рецептов для этого ответа. "
        "Выбери лучший подходящий вариант из списка, переведи на русский и адаптируй под пользователя. "
        "Не придумывай блюдо с нуля. Сохраняй source_recipe_id выбранного источника. "
        f"{secure.wrap_untrusted(source_json, f'рецепты {provider}')}\n"
    )


def _with_recipe_source(item, sources, index=0):
    result = dict(item or {})
    sources = [source for source in (sources or []) if source.get("id")]
    if not sources:
        return result
    by_id = {str(source["id"]): source for source in sources}
    source_id = str(
        result.get("source_recipe_id") or result.get("source_meal_id")
        or result.get("spoonacular_id") or result.get("themealdb_id") or ""
    )
    source = by_id.get(source_id)
    if not source:
        # Никогда не подставляем фото соседнего рецепта по позиции: если модель
        # потеряла или исказила source_recipe_id, безопаснее показать карточку без
        # изображения, чем визуально выдать другое блюдо за выбранное.
        result.pop("image", None)
        return result
    result["source_recipe_id"] = str(source["id"])
    if source.get("thumbnail"):
        result["image"] = str(source.get("thumbnail") or "").strip()
    if source.get("source_provider") == "spoonacular":
        result["spoonacular_id"] = str(source["id"])
        result["spoonacular_source_name"] = str(source.get("name") or "")
    else:
        result["source_meal_id"] = str(source["id"])
        result["themealdb_id"] = str(source["id"])
        result["themealdb_source_name"] = str(source.get("name") or "")
    return result


def _source_amount(value) -> str:
    if value in (None, ""):
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _source_ingredient_label(item) -> str:
    if not isinstance(item, dict):
        return " ".join(str(item or "").split())
    original = " ".join(str(item.get("original") or "").split())
    if original:
        return original
    measure = " ".join(str(item.get("measure") or "").split())
    if not measure:
        measure = " ".join(
            part for part in (_source_amount(item.get("amount")), str(item.get("unit") or "").strip())
            if part
        )
    name = " ".join(str(item.get("name") or "").split())
    return " ".join(part for part in (measure, name) if part).strip()


def _source_instruction_steps(source) -> list[str]:
    instructions = source.get("instructions") or []
    if isinstance(instructions, list):
        return [" ".join(str(item).split()).strip(" -•") for item in instructions if str(item).strip()]
    text = " ".join(str(instructions).split())
    if not text:
        return []
    parts = [part.strip() for part in re.split(r"(?<=[.!?])\s+", text) if part.strip()]
    return parts or [text]


def _source_recipe_card(source) -> dict:
    """Build a usable recipe from source data only, without any LLM call."""
    if not isinstance(source, dict) or not source.get("name"):
        return {}
    ingredients = [
        _source_ingredient_label(item) for item in source.get("ingredients") or []
    ]
    ingredients = [item for item in ingredients if item]
    minutes = _home_minutes(source.get("ready_minutes"))
    servings = source.get("servings")
    steps = _source_instruction_steps(source)
    cuisine = _resolve_home_cuisine(
        source.get("area") or source.get("cuisine"),
        source.get("name"), ingredients, steps,
    )
    card = {
        "source_recipe_id": str(source.get("id") or ""),
        "name": " ".join(str(source.get("name") or "").split()),
        "cuisine": cuisine,
        "time": f"{minutes} мин" if minutes else "",
        "servings": f"{servings} порц." if servings else "",
        "ingredients": ", ".join(ingredients),
        "steps": steps,
        "missing_ingredients": [
            " ".join(str(item).split()) for item in source.get("missed_ingredients") or []
            if str(item).strip()
        ],
        "image": str(source.get("thumbnail") or "").strip(),
        "code_fallback": True,
    }
    return _with_recipe_source(card, [source])


def _recipe_is_russian(recipe) -> bool:
    """Не выпускает внешний или AI-рецепт с непереведёнными полями в UI."""
    if not isinstance(recipe, dict):
        return False
    visible = [recipe.get("name"), recipe.get("ingredients")]
    steps = recipe.get("steps") or []
    if isinstance(steps, str):
        steps = [steps]
    visible.extend(steps)
    return bool(visible) and all(re.search(r"[а-яё]", str(value or ""), re.I) for value in visible)


def _source_fallback_card(sources) -> dict:
    for source in sources or []:
        card = _source_recipe_card(source)
        if (_recipe_is_russian(card)
                and card.get("name") and card.get("ingredients") and card.get("steps")):
            return card
    return {}


def _source_home_idea(source, context) -> dict:
    card = _source_recipe_card(source)
    if not card:
        return {}
    provider = "Spoonacular" if source.get("source_provider") == "spoonacular" else "базы рецептов"
    idea = _normalize_home_idea({
        **card,
        "minutes": card.get("time"),
        "ingredients": [
            _source_ingredient_label(item) for item in source.get("ingredients") or []
        ],
        "reason": f"Базовый рецепт из {provider} — без AI-адаптации.",
        "tip": "",
    }, context)
    idea.update({
        "missing_ingredients": card.get("missing_ingredients") or [],
        "image": card.get("image") or "",
        "servings": card.get("servings") or "",
        "code_fallback": True,
    })
    if not _recipe_is_russian(idea):
        return {}
    if not idea.get("steps"):
        idea["steps"] = [
            {"text": step, "minutes": None} for step in _source_instruction_steps(source)
        ]
    return _with_recipe_source(idea, [source])


_HOME_MEAL_NEED = {"baking": "Сейчас нужна ВЫПЕЧКА.", "snack": "Сейчас нужна ЗАКУСКА.", "soup": "Сейчас нужен СУП.",
                   "dessert": "Сейчас нужен ДЕСЕРТ."}
_HOME_MEAL_LABELS = {
    "breakfast": "завтрак",
    "lunch": "обед",
    "dinner": "ужин",
    # «Из моих продуктов» → выбор: что приготовить кроме приёма пищи.
    "baking": "выпечку",
    "snack": "закуску",
    "soup": "суп",
    "dessert": "десерт",
}
# Что едят на этот приём пищи — подсказка модели; блюда, которые на завтрак не едят, отклоняются кодом.
_HOME_MEAL_RULES = {
    "breakfast": ("Это ЗАВТРАК — максимально лёгкий, готовится не дольше 10 минут: каша, омлет, яичница, тосты, "
                  "бутерброды, творог, йогурт или гранола с фруктами, смузи-боул. Без теста, выпечки и долгой варки; "
                  "minutes — не больше 10. Не предлагай пасту, суп, салат с "
                  "морепродуктами, стейк, плов, рагу и другие блюда для обеда или ужина. Если продуктов для "
                  "завтрака не хватает, всё равно предложи завтрак из того, что есть, а 1–3 недостающих продукта "
                  "(яйца, хлеб, молоко…) укажи в missing."),
    "lunch": "Это ОБЕД: суп, сытный салат, паста, крупа или мясо с гарниром. Не предлагай десерты и выпечку к кофе.",
    "dinner": "Это УЖИН: горячее блюдо — мясо, рыба, паста, овощи или крупа. Не предлагай кашу, сырники и десерты.",
    "baking": "Это ВЫПЕЧКА: пирог, кекс, печенье, булочки, киш, пирожки или хлеб — популярный и проверенный рецепт.",
    "snack": "Это ЗАКУСКА: лёгкое блюдо или закуска к столу — брускетты, хумус, салат, рулетики, тарталетки.",
    "soup": "Это СУП: популярный домашний суп — борщ, крем-суп, куриный суп, минестроне, том-ям.",
    "dessert": ("Это ДЕСЕРТ: сладкое к чаю или после еды — печёные яблоки, панна-котта, тирамису, мусс, пудинг, "
                "чизкейк, фрукты с кремом. Не предлагай основные блюда, супы и закуски."),
}
_NOT_BREAKFAST_RE = re.compile(
    r"(?:паст[аыу]|спагетти|лазань|ризотто|суп|борщ|щи\b|солянк|плов|стейк|жарко|рагу|гуляш|бургер|пицц|"
    r"шашлык|карри|рамен|лапш)", re.IGNORECASE,
)


# Завтрак до 10 минут: тесто, выпечка и долгая варка — не завтрак будних дней.
_SLOW_BREAKFAST_RE = re.compile(
    r"(?:пирог|кростат|crostata|ciambellone|maritozzi|bombolon|torta|кекс|торт|выпечк|хачапури|ачма|кубдари|"
    r"блин|оладь|сырник|запеканк|доса|идли|ваада|пури\b|паратх|баоцзы|мантоу|ютяо|шаобин|бёрек|гёзлеме|"
    r"tamales|pan dulce|brioche|madeleine|chausson|pain perdu|crêpe|джок|као том|конджи|окаю|гоми|мчади)",
    re.IGNORECASE,
)


# «Из моих продуктов» → вид блюда: рецепт должен им быть (выпечка — не роллы, суп — не салат).
_KIND_RE = {
    "baking": re.compile(r"пирог|пирожк|кекс|маффин|печень|булоч|булк|хлеб|багет|фокачч|чиабатт|киш|тарт|торт|"
                         r"шарлотк|штрудел|ватрушк|плюшк|рулет|кулич|лепёшк|лепешк|пицц|круассан|бриош|скон|"
                         r"галет|запеканк|брауни|хачапури|самса|бёрек|берек|выпеч|пирожн|эклер|вафл|blondie|"
                         r"cake|pie|bread|tart|cookie|muffin|quiche|focaccia", re.I),
    "soup": re.compile(r"суп|борщ|щи\b|бульон|похлёбк|похлебк|рамен|том[- ]ям|том кха|солянк|уха\b|минестроне|"
                       r"чорба|чорбасы|харчо|окрошк|гаспачо|рассольник|свекольник|мисо|фо\b|лагман|шурпа|"
                       r"чихиртма|крем-суп|велюте|potage|soup|soupe|zuppa|sopa", re.I),
    "dessert": re.compile(r"десерт|мусс|пудинг|панна|тирамису|чизкейк|крем-брюле|желе|сорбет|морожен|парфе|суфле|"
                          r"печ[её]ные яблок|фрукты с|ягоды с|фруктов\w* салат|торт|брауни|пирожн|безе|меренг|"
                          r"пахлав|халв|лукум|сырник|шарлотк|штрудел|кекс|маффин|печенье|творожн\w* десерт|"
                          r"dessert|mousse|pudding|panna|tiramisu|cheesecake|sorbet|gelato|cake|pie", re.I),
}


# Закуска: лёгкое к столу. Явные закуски принимаются сразу; основное горячее, суп и сладкая выпечка — нет.
_SNACK_RE = re.compile(r"закуск|брускет|кростини|канапе|тарталет|рулетик|хумус|гуакамоле|цацики|баба ?гану|"
                       r"дип|паштет|салат|сэндвич|бутерброд|тост|крутон|чипс|начос|спринг-?ролл|"
                       r"фаршированн|антипаст|тапас|мезе|пхали|капрезе|карпаччо|тартар|сыр|оливк|орешк|"
                       r"bruschett|crostini|canap|hummus|guacamole|salad|toast|tapas|meze", re.I)
_NOT_SNACK_RE = re.compile(r"суп|борщ|щи\b|бульон|плов|рагу|гуляш|жарко|карри|стейк|паст[аыу]\b|спагетти|"
                           r"лазань|ризотто|котлет|запеканк|торт|пирог|кекс|шарлотк|десерт|каша", re.I)


def fits_meal(idea, meal) -> bool:
    """Подходит ли блюдо к приёму пищи: на завтрак — не обеденное (паста, суп, стейк…) и не долгое (выпечка, тесто);
    выпечка и суп «Из моих продуктов» — действительно выпечка и суп (по названию)."""
    name = str((idea or {}).get("name") or "")
    if meal in _KIND_RE:
        return bool(_KIND_RE[meal].search(name))
    if meal == "snack":  # закуска — не основное горячее, не суп и не сладкая выпечка
        return bool(_SNACK_RE.search(name)) or not _NOT_SNACK_RE.search(name)
    return meal != "breakfast" or not (_NOT_BREAKFAST_RE.search(name) or _SLOW_BREAKFAST_RE.search(name))

_HOME_NATURAL_INGREDIENTS = {
    "соус сои": "соевый соус",
    "соус из сои": "соевый соус",
    "соус соевый": "соевый соус",
    "масло оливковое": "оливковое масло",
    "масло сливочное": "сливочное масло",
    "масло подсолнечное": "подсолнечное масло",
    "молоко кокосовое": "кокосовое молоко",
    "молоко овсяное": "овсяное молоко",
    "сыр твердый": "твёрдый сыр",
    "сыр твёрдый": "твёрдый сыр",
    "твердый сыр": "твёрдый сыр",
    "сливки открытые": "открытые сливки",
    "паста томатная": "томатная паста",
    "перец болгарский": "болгарский перец",
    "лук репчатый": "репчатый лук",
    "сыр пармезан": "пармезан",
}

_HOME_SYNONYM_GROUPS = (
    ("соевый соус", "соус сои", "соус из сои"),
    ("цукини", "кабачок", "кабачки"),
    ("помидор", "помидоры", "томат", "томаты"),
    ("нут", "турецкий горох"),
    ("батат", "сладкий картофель"),
    ("баклажан", "синенький", "синенькие"),
    ("кинза", "кориандр"),
    ("рукола", "руккола"),
    ("пармезан", "сыр пармезан"),
)

_HOME_CATEGORY_PAIRS = {
    frozenset(("мясо и птица", "крупы, макароны и хлеб")),
    frozenset(("рыба и морепродукты", "крупы, макароны и хлеб")),
    frozenset(("колбасы и полуфабрикаты", "крупы, макароны и хлеб")),
    frozenset(("молочное и яйца", "крупы, макароны и хлеб")),
    frozenset(("молочное и яйца", "соусы и специи")),
    frozenset(("овощи и зелень", "соусы и специи")),
    frozenset(("овощи и зелень", "фрукты и ягоды")),
}

_HOME_TECHNICAL_REASON_RE = re.compile(
    r"(?:поскольку|так как).{0,35}холодильник|"
    r"(?:на основе|исходя из).{0,35}(?:содержим|продукт)|"
    r"содержим.{0,20}холодильник|данн.{0,20}холодильник|"
    r"в холодильнике (?:есть|имеется|находится)|"
    r"(?:рецепт|блюдо) (?:выбран|подобран).{0,25}(?:продукт|ингредиент)|"
    r"доступн.{0,15}(?:ингредиент|продукт)|"
    r"(?:учитывая|с уч[её]том).{0,25}(?:холодильник|продукт|содержим)|"
    r"оптимальн.{0,15}выбор",
    re.IGNORECASE,
)

_HOME_GENERIC_TIP_RE = re.compile(
    r"используй(?:те)? свежие продукты|"
    r"не бой(?:ся|тесь) экспериментировать|"
    r"добав(?:ь|ьте).{0,25}(?:чеснок.{0,10}лук|лук.{0,10}чеснок).{0,25}(?:аромат|вкус)|"
    r"добав(?:ь|ьте) .* по вкусу|"
    r"готовь(?:те)? с любовью",
    re.IGNORECASE,
)

_HOME_FORMAL_TO_INFORMAL = {
    "приготовьте": "приготовь",
    "обжарьте": "обжарь",
    "добавьте": "добавь",
    "используйте": "используй",
    "оставьте": "оставь",
    "снимите": "сними",
    "перемешайте": "перемешай",
    "нарежьте": "нарежь",
    "разогрейте": "разогрей",
    "подавайте": "подавай",
    "варите": "вари",
    "готовьте": "готовь",
    "влейте": "влей",
    "дайте": "дай",
    "смешайте": "смешай",
    "посолите": "посоли",
    "измельчите": "измельчи",
    "запекайте": "запекай",
    "жарьте": "жарь",
    "накройте": "накрой",
    "держите": "держи",
    "выложите": "выложи",
    "переверните": "переверни",
    "доведите": "доведи",
    "убавьте": "убавь",
    "промойте": "промой",
    "замочите": "замочи",
    "взбейте": "взбей",
    "натрите": "натри",
}

_HOME_FORMAL_IMPERATIVE_RE = re.compile(r"\b[а-яё]+(?:йте|ите)\b", re.IGNORECASE)


def _home_meal_for_hour(hour: int) -> str:
    """Тип блюда для главного экрана по локальному времени пользователя/бота."""
    if 6 <= hour < 11:
        return "breakfast"
    if 11 <= hour < 16:
        return "lunch"
    return "dinner"


def _home_string_list(value) -> list[str]:
    if isinstance(value, list):
        raw = value
    elif isinstance(value, str):
        raw = re.split(r"[,;\n]+", value)
    else:
        return []
    result = []
    seen = set()
    for item in raw:
        text = " ".join(str(item or "").split()).strip(" -•")
        key = text.casefold()
        if text and key not in seen:
            seen.add(key)
            result.append(text)
    return result


_HOME_QUANTITY = (
    r"(?:\d+[¼½¾⅓⅔]?|[¼½¾⅓⅔])(?:[.,]\d+)?(?:\s*[–-]\s*\d+(?:[.,]\d+)?)?\s*"
    r"(?:г|кг|мл|л|шт\.?|зубчик(?:а|ов)?|ст\.\s*л\.?|ч\.\s*л\.?|стакан(?:а|ов)?|упаковк(?:а|и|ок))"
)


_FRACTIONS = {"0.25": "¼", "0.5": "½", "0.75": "¾", "0.33": "⅓", "0.67": "⅔"}


def _tidy_numbers(text) -> str:
    """«8.0 яйца» → «8 яйца», «0.5 стакана» → «½ стакана», «1.5» → «1½»."""
    text = re.sub(r"(\d+)[.,]0+\b", r"\1", str(text or ""))

    def fraction(match):
        whole, part = match.group(1), "0." + match.group(2)
        symbol = _FRACTIONS.get(part[:4])
        metric = re.match(r"\s*(?:г|кг|мл|л)\b", match.string[match.end():])
        if not symbol or metric:
            return match.group(0)
        return symbol if whole == "0" else whole + symbol

    return re.sub(r"\b(\d+)[.,](\d{1,2})\d*\b", fraction, text)


def _home_natural_ingredient(value) -> str:
    text = " ".join(_tidy_numbers(value).lower().replace("ё", "е").split()).strip(" -•.,")
    quantity = ""
    to_taste = re.fullmatch(r"(.+?)\s+(по\s+вкусу)", text)
    if to_taste:  # «соль по вкусу» — количество, как «200 г»; иначе чистка имени обрезала бы хвост («соль по»)
        names = [_home_natural_ingredient(part) for part in re.split(r"\s+и\s+", to_taste.group(1))]
        return f"{' и '.join(name for name in names if name)} по вкусу".strip()
    prefix = re.fullmatch(rf"({_HOME_QUANTITY})\s+(.+)", text, re.I)
    suffix = re.fullmatch(rf"(.+?)\s+({_HOME_QUANTITY})", text, re.I)
    if prefix:
        quantity, text = prefix.group(1), prefix.group(2)
    elif suffix:
        text, quantity = suffix.group(1), suffix.group(2)
    if re.search(r"(?:\bшт|\b(?:ст|ч)\.\s*л)$", quantity, re.I):
        quantity += "."
    natural = _HOME_NATURAL_INGREDIENTS.get(text, text)
    # Возвращаем принятую в модели холодильника форму, затем ещё раз исправляем
    # порядок слов: clean_name знает больше пользовательских вариантов.
    natural = _fridge_clean_name(natural) or natural
    natural = _HOME_NATURAL_INGREDIENTS.get(natural.replace("ё", "е"), natural)
    return f"{natural} {quantity}".strip()


def _home_semantic_ingredient_key(value) -> str:
    value = re.sub(rf"(?:^|\s){_HOME_QUANTITY}(?:\s|$)", " ", str(value or ""), flags=re.I)
    natural = _home_natural_ingredient(value).replace("ё", "е")
    for index, group in enumerate(_HOME_SYNONYM_GROUPS):
        normalized_group = {_home_natural_ingredient(item).replace("ё", "е") for item in group}
        if natural in normalized_group:
            return f"synonym:{index}"
    return natural


def _home_normalize_voice(value) -> str:
    text = str(value or "")
    for formal, informal in _HOME_FORMAL_TO_INFORMAL.items():
        text = re.sub(
            rf"\b{formal}\b",
            lambda match: informal.capitalize() if match.group(0)[:1].isupper() else informal,
            text,
            flags=re.IGNORECASE,
        )
    return text


def _home_human_reason(value, context: dict) -> str:
    reason = _home_one_sentence(_home_normalize_voice(value))
    if (reason and not _HOME_TECHNICAL_REASON_RE.search(reason)
            and not _HOME_FORMAL_IMPERATIVE_RE.search(reason)):
        return reason
    meal = _HOME_MEAL_LABELS.get(context.get("meal"), "приём пищи")
    if context.get("available"):
        return f"Быстрый {meal} из твоих продуктов"
    return f"Простой {meal} без лишних сложностей"


def _home_useful_tip(value) -> str:
    tip = _home_one_sentence(_home_normalize_voice(value))
    return "" if (_HOME_GENERIC_TIP_RE.search(tip)
                  or _HOME_FORMAL_IMPERATIVE_RE.search(tip)) else tip


def _home_clean_substitution(value) -> str:
    text = re.sub(
        r"^(?:подойд[её]т|можно использовать|используй|возьми|замени(?:ть)? на)\s+",
        "",
        str(value or "").strip(),
        flags=re.IGNORECASE,
    )
    return _home_natural_ingredient(text)


def _home_valid_substitution(source, replacement) -> bool:
    """Отсекает тот же продукт под другим именем и явно несовместимые категории."""
    source = _home_natural_ingredient(source)
    replacement = _home_clean_substitution(replacement)
    if not source or not replacement:
        return False
    if _home_semantic_ingredient_key(source) == _home_semantic_ingredient_key(replacement):
        return False
    source_cat = _fridge_cat(source)
    replacement_cat = _fridge_cat(replacement)
    if source_cat == replacement_cat:
        return True
    return frozenset((source_cat, replacement_cat)) in _HOME_CATEGORY_PAIRS


def _home_exact_fridge_names(values, available) -> list[str]:
    """Не даёт модели приписать холодильнику продукт, которого там нет."""
    by_name = {
        _home_semantic_ingredient_key(name): _home_natural_ingredient(name)
        for name in available
    }
    result = []
    for value in _home_string_list(values):
        actual = by_name.get(_home_semantic_ingredient_key(value))
        if actual and actual not in result:
            result.append(actual)
    return result


def _home_minutes(value) -> int | None:
    match = re.search(r"\d+", str(value or ""))
    if not match:
        return None
    minutes = int(match.group())
    return minutes if 1 <= minutes <= 360 else None


def _home_one_sentence(value) -> str:
    text = " ".join(str(value or "").split()).strip()
    return re.split(r"(?<=[.!?…])\s+", text, maxsplit=1)[0] if text else ""


def _home_steps(value) -> list[dict]:
    """Компактные шаги полного рецепта в едином обращении на «ты»."""
    if not isinstance(value, list):
        return []
    result = []
    for item in value[:6]:
        structured = isinstance(item, dict)
        if structured:
            text = item.get("text")
            minutes = _home_minutes(item.get("minutes"))
        else:
            text = item
            minutes = None
        text = " ".join(_home_normalize_voice(text).split()).strip(" -•")
        has_time = bool(re.search(r"\d+(?:\s*[–-]\s*\d+)?\s*(?:мин|минут)", text, re.I))
        text = re.sub(
            r"\s*(?:—|-|,)?\s*\d+(?:\s*[–-]\s*\d+)?\s*мин(?:ут(?:а|ы|у)?|\.)?",
            "",
            text,
            flags=re.I,
        ).strip(" -—,.;")
        sentences = [part.strip() for part in re.split(r"(?<=[.!?…])\s+", text) if part.strip()]
        text = " ".join(sentences[:2]) if sentences else text
        if not structured and not has_time:
            minutes = 2
        if not text or _HOME_FORMAL_IMPERATIVE_RE.search(text):  # шаг без минут — тоже шаг: время необязательно
            continue
        result.append({"text": text, "minutes": minutes})
    # Главная карточка всегда показывает три шага. Соседние короткие действия
    # объединяем, чтобы не терять инструкцию из полного рецепта.
    while len(result) > 3:
        pair_index = min(
            range(len(result) - 1),
            key=lambda index: len((result[index]["text"] + " " + result[index + 1]["text"]).split()),
        )
        first, second = result[pair_index:pair_index + 2]
        result[pair_index:pair_index + 2] = [{
            "text": f"{first['text'].rstrip('.!?…')}. {second['text']}",
            "minutes": (first.get("minutes") or 0) + (second.get("minutes") or 0) or None,
        }]
    return result if 2 <= len(result) <= 3 else []


_EUROPEAN_CUISINE_ALIASES = {
    "british", "dutch", "belgian", "polish", "portuguese", "swedish",
    "danish", "norwegian", "finnish", "austrian", "swiss", "irish",
    "czech", "hungarian", "romanian", "balkan", "ukrainian",
}
_EUROPEAN_INGREDIENT_MARKERS = (
    "сливоч", "пармезан", "моцарел", "картоф", "лук-порей", "бекон",
    "ветчин", "сметан", "оливков", "тимьян", "розмарин",
)
_EUROPEAN_TECHNIQUE_MARKERS = ("запек", "туш", "гратен", "пассер", "обжар")


def _resolve_home_cuisine(raw_cuisine, name, ingredients, steps) -> str:
    """Сохраняет реальную кухню и ставит европейский fallback только уверенно."""
    cuisine = str(raw_cuisine or "").strip().lower()
    if cuisine in RECIPE_CUISINE_CODES:
        return cuisine
    if cuisine in _EUROPEAN_CUISINE_ALIASES:
        return "european"
    text = " ".join([
        str(name or ""),
        *[str(item or "") for item in ingredients],
        *[str(item.get("text", "") if isinstance(item, dict) else item) for item in steps],
    ]).casefold()
    ingredient_hits = sum(marker in text for marker in _EUROPEAN_INGREDIENT_MARKERS)
    technique_hit = any(marker in text for marker in _EUROPEAN_TECHNIQUE_MARKERS)
    if ingredient_hits >= 2 and technique_hit:
        return "european"
    return "international"


def _normalize_home_idea(data, context: dict) -> dict:
    """Нормализует AI-ответ и структурно скрывает недостоверные блоки."""
    data = data if isinstance(data, dict) else {}
    available = context.get("available") or []
    has_fridge = bool(context.get("has_fridge"))

    name = " ".join(str(data.get("name") or "").split()).strip()
    reason = _home_human_reason(data.get("reason"), context)
    tip = _home_useful_tip(data.get("tip"))
    ingredients = [_home_natural_ingredient(item) for item in _home_string_list(data.get("ingredients"))]
    # «2 порции» из источника — не продукт.
    ingredients = [item for item in ingredients if not re.search(r"\bпорци|\bserving|^ваш", item)]  # «ваши продукты»
    steps = _home_steps(data.get("steps"))
    cuisine = _resolve_home_cuisine(data.get("cuisine"), name, ingredients, steps)
    ingredient_keys = {_home_semantic_ingredient_key(item) for item in ingredients}
    use_first = _home_exact_fridge_names(data.get("use_first"), available) if has_fridge else []
    use_first = [item for item in use_first if _home_semantic_ingredient_key(item) in ingredient_keys]

    missing = ([_home_natural_ingredient(item) for item in _home_string_list(data.get("missing"))]
               if has_fridge else [])
    available_keys = {_home_semantic_ingredient_key(name) for name in available}
    missing = [
        item for item in missing
        if (_home_semantic_ingredient_key(item) in ingredient_keys
            and _home_semantic_ingredient_key(item) not in available_keys)
    ][:3]

    substitution = data.get("substitution") if isinstance(data.get("substitution"), dict) else {}
    substitution_for = _home_natural_ingredient(substitution.get("for"))
    substitution_product = _home_clean_substitution(substitution.get("product"))
    substitution_from_fridge = bool(substitution.get("from_fridge"))
    missing_keys = {_home_semantic_ingredient_key(item) for item in missing}
    if (not missing
            or _home_semantic_ingredient_key(substitution_for) not in missing_keys
            or not _home_valid_substitution(substitution_for, substitution_product)):
        substitution = None
    elif substitution_from_fridge:
        exact = _home_exact_fridge_names([substitution_product], available)
        substitution = {
            "for": substitution_for,
            "product": exact[0],
        } if exact else None
    elif substitution_product:
        substitution = {"for": substitution_for, "product": substitution_product}
    else:
        substitution = None

    return {
        "source_recipe_id": str(
            data.get("source_recipe_id") or data.get("source_meal_id")
            or data.get("spoonacular_id") or data.get("themealdb_id") or ""
        ),
        "spoonacular_id": str(data.get("spoonacular_id") or ""),
        "spoonacular_source_name": str(data.get("spoonacular_source_name") or ""),
        "reason": reason,
        "name": name,
        "cuisine": cuisine,
        "minutes": _breakfast_minutes(_home_minutes(data.get("minutes")), context.get("meal")),
        "ingredients": ingredients,
        "steps": steps,
        "use_first": use_first,
        "missing": missing,
        "substitution": substitution,
        "tip": tip,
        "missing_ingredients": _home_string_list(data.get("missing_ingredients")),
        "image": str(data.get("image") or "").strip(),
        "servings": str(data.get("servings") or "").strip(),
        "code_fallback": bool(data.get("code_fallback")),
        "dish": str(data.get("dish") or ""),
    }


def _dish_ready(idea) -> bool:
    """Рецепт блюда меню годится: есть ингредиенты и шаги по-русски (название, кухня и совет — из меню/по желанию)."""
    if not isinstance(idea, dict) or not idea.get("ingredients") or not idea.get("steps"):
        return False
    texts = [*idea.get("ingredients"), *(step.get("text") for step in idea.get("steps") if isinstance(step, dict))]
    # Пара строк латиницей («соус Sriracha», «Kewpie») рецепт не портит — важно, что он в целом по-русски.
    russian = sum(bool(re.search(r"[а-яё]", str(text or ""), re.I)) for text in texts)
    return bool(texts) and russian * 5 >= len(texts) * 4


# Рецепт блюда меню без ИИ — по типу блюда (из названия и пояснения): лучше простой честный рецепт, чем «не собрать».
_DISH_TEMPLATES = (
    (r"омлет|джиао|яичниц|фриттат|тамаго|шакшук|менемен|яйц",
     ["яйца 3 шт.", "молоко 2 ст. л.", "лук 1/2 шт.", "масло 1 ст. л.", "соль, перец"],
     ["Взбей яйца с молоком, солью и перцем", "Обжарь нарезанный лук на масле 2–3 минуты",
      "Влей яйца и готовь на среднем огне под крышкой, пока края не схватятся"],
     "Сними с огня, когда центр ещё чуть влажный: дойдёт под крышкой"),
    (r"блин|оладь|панкейк|сырник|блинчик|crêpe|crepe|pancake",
     ["мука 120 г", "молоко 200 мл", "яйцо 1 шт.", "сахар 1 ст. л.", "масло 1 ст. л.", "соль"],
     ["Взбей яйцо с сахаром и солью, влей молоко", "Вмешай муку до гладкости без комков",
      "Жарь на разогретой смазанной сковороде с двух сторон до золотистого цвета"],
     "Дай тесту постоять 10 минут — клейковина расслабится, и края не будут рваться"),
    (r"кекс|пирог|торт|выпеч|печень|crostat|ciambell|biscott|cake|шарлотк|манник|брауни",
     ["мука 200 г", "сахар 120 г", "яйца 2 шт.", "сливочное масло 80 г", "молоко 100 мл", "разрыхлитель 1 ч. л."],
     ["Взбей яйца с сахаром, добавь растопленное масло и молоко",
      "Вмешай муку с разрыхлителем и вылей тесто в форму",
      "Выпекай при 180 °C 35–40 минут, до сухой шпажки"],
     "Не открывай духовку первые 20 минут — тесто не осядет"),
    (r"суп|бульон|том ям|рамен|мисо|борщ|щи|уха|харчо|чорба|похлёб|похлеб",
     ["курица или говядина 300 г", "картофель 2 шт.", "морковь 1 шт.", "лук 1 шт.", "зелень", "соль, перец"],
     ["Залей мясо водой, доведи до кипения, сними пену и вари 30 минут",
      "Добавь нарезанные картофель, морковь и лук и вари ещё 15–20 минут",
      "Посоли, поперчи и посыпь зеленью перед подачей"],
     "Дай супу постоять под крышкой 10 минут — вкус станет глубже"),
    (r"рис|плов|као|ризотто|паэль|бирьян|наси",
     ["рис 150 г", "курица 200 г", "яйцо 1 шт.", "лук 1 шт.", "соевый соус 1 ст. л.", "масло 1 ст. л."],
     ["Отвари рис и дай ему остыть", "Обжарь нарезанную курицу с луком на сильном огне 6–8 минут",
      "Добавь рис, яйцо и соус и жарь, помешивая, 3–4 минуты"],
     "Холодный рис со вчерашнего дня жарится лучше: зёрна не слипаются"),
    (r"паст|спагет|лапш|удон|пад тай|лазан|пенне|макарон|феттуч",
     ["паста 120 г", "чеснок 2 зубчика", "томаты 2 шт.", "сыр 30 г", "масло 1 ст. л.", "соль"],
     ["Отвари пасту в подсоленной воде, сохрани половник воды",
      "Обжарь чеснок на масле, добавь нарезанные томаты и туши 5 минут",
      "Смешай пасту с соусом, влей немного воды от варки и посыпь сыром"],
     "Вода от варки свяжет соус с пастой и сделает его гладким"),
    (r"салат",
     ["огурец 1 шт.", "томаты 2 шт.", "зелень", "лук 1/4 шт.", "масло 1 ст. л.", "лимонный сок, соль"],
     ["Нарежь овощи и лук", "Смешай масло с лимонным соком и солью", "Заправь салат прямо перед подачей"],
     "Соли салат в самом конце — овощи не пустят сок"),
)
_DISH_DEFAULT = (
    ["курица или говядина 300 г", "лук 1 шт.", "морковь 1 шт.", "томатная паста 1 ст. л.", "масло 1 ст. л.",
     "соль, перец"],
    ["Нарежь мясо и обжарь на масле до румяной корочки",
     "Добавь лук и морковь и готовь 5 минут", "Влей полстакана воды с томатной пастой и туши под крышкой 20 минут"],
    "Не перекладывай мясо в сковороде — корочка получится только в один слой")


def _breakfast_minutes(minutes, meal):
    """Завтрак — не дольше BREAKFAST_MINUTES: AI иногда пишет «15 мин» на яичницу; остальное — как есть."""
    if meal == "breakfast" and minutes:
        return min(int(minutes), BREAKFAST_MINUTES)
    return minutes


def _dish_local_idea(dish, context, cuisine) -> dict:
    """Рецепт блюда меню без ИИ: шаблон по типу блюда (омлет, суп, рис, паста, салат, тушёное)."""
    text = f"{dish.get('name') or ''} {dish.get('note') or ''}".casefold()
    ingredients, steps, tip = next(((ing, st, tp) for pattern, ing, st, tp in _DISH_TEMPLATES
                                    if re.search(pattern, text)), _DISH_DEFAULT)
    return {"name": dish["name"], "dish": dish["name"], "cuisine": cuisine or "international",
            "minutes": BREAKFAST_MINUTES if context.get("meal") == "breakfast" else 25,
            "reason": str(dish.get("note") or dish["name"]), "tip": tip, "ingredients": list(ingredients),
            "steps": [{"text": step, "minutes": None} for step in steps], "code_fallback": True}


def _home_idea_complete(idea) -> bool:
    if not isinstance(idea, dict):
        return False
    required = ("name", "minutes", "ingredients", "steps")
    if not all(idea.get(field) for field in required):
        return False
    # Название может быть оригинальным латиницей («Ciambellone», «Ratatouille» — так пишет меню дня);
    # что ответ русский, проверяют ингредиенты и шаги.
    visible_texts = list(idea.get("ingredients") or [])
    visible_texts.extend(step.get("text") for step in (idea.get("steps") or []))
    if not all(re.search(r"[а-яё]", str(text or ""), re.I) for text in visible_texts):
        return False
    return bool(idea.get("reason") and idea.get("tip"))


def _home_idea_context(cid, now=None, cuisine=None, meal=None) -> dict:
    """cuisine — разовый выбор кухни из «Новый рецепт»: меняет подсказку модели,
    но не подпись кэша, поэтому новый рецепт становится рецептом дня этого приёма пищи."""
    now = now or datetime.now(TZ)
    raw_fridge = store.get_list(config.FRIDGE_KEY, str(cid))
    fridge = _fridge_migrate(raw_fridge)
    available = _fridge_available(fridge)  # мои продукты, без того, из чего не готовят
    unavailable = []  # невыбранное в базовом наборе — не «закончилось», а просто не любимое
    profile = store.get_profile(cid)
    diet_prefs = " ".join(str(profile.get("diet_prefs") or "").split())
    import settings as user_settings
    restrictions = user_settings.food_restrictions_prompt(cid)
    if restrictions:  # ограничения из Настроек — обязательные для рецепта
        diet_prefs = f"{diet_prefs}; {restrictions}".strip("; ")
    raw_memory_prefs = profile.get("prefs") or []
    if not isinstance(raw_memory_prefs, list):
        raw_memory_prefs = [raw_memory_prefs]
    memory_prefs = [str(item).strip() for item in raw_memory_prefs if str(item).strip()][:20]
    meal = meal if meal in _HOME_MEAL_LABELS else _home_meal_for_hour(now.hour)  # выбор «Из моих продуктов»
    import settings as cooking_settings
    cuisine_codes = cooking_settings.cuisines(cid)
    signature_data = {
        "date": now.date().isoformat(),
        "home_copy_version": 15,  # 15 — «Горячее» и «Десерт»;  # 14 — проверка вида блюда (выпечка, закуска, суп) и у сохранённых рецептов
        "meal": meal,
        "available": available,
        "unavailable": unavailable,
        "diet_prefs": diet_prefs,
        "memory_prefs": memory_prefs,
        "cuisines": _cuisine_context(cid),
        "cuisine_codes": cuisine_codes,
    }
    pool_signature_data = {
        **signature_data,
        "month": now.strftime("%Y-%m"),
    }
    pool_signature_data.pop("date", None)
    signature = hashlib.sha256(
        json.dumps(signature_data, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    pool_signature = hashlib.sha256(
        json.dumps(pool_signature_data, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    override = {}
    if cuisine:
        label = next((label for key, label in cooking_settings.CUISINE_OPTIONS if key == cuisine), cuisine)
        override = {"cuisine_codes": [cuisine], "cuisines": f"только {label.split(' ', 1)[-1]} кухня"}
    return {
        **signature_data,
        **override,
        "has_fridge": bool(available),
        "signature": signature,
        "month": pool_signature_data["month"],
        "pool_signature": pool_signature,
    }


@functools.lru_cache(maxsize=1)
def _cookbook() -> tuple:
    """Кулинарная книга владельца (data/home_recipes.json, из Notion «Cooking / Recipes»): {name, meals, ingredients}."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "home_recipes.json")
    try:
        with open(path, encoding="utf-8") as fh:
            return tuple(item for item in json.load(fh) if isinstance(item, dict) and item.get("name"))
    except (OSError, ValueError):
        return ()


def cookbook_matches(available, meal, avoid=(), limit=5) -> list:
    """Блюда книги для этого приёма пищи, где главный продукт (первый) — из отмеченных групп; больше совпадений —
    выше; недавно показанные (avoid) — в конец."""
    from fridge_model import match_group
    marked = {match_group(re.sub(r"\s*\(.*?\)", "", str(name))) for name in available or ()} - {None}
    if not marked:
        return []
    avoided = {str(name).casefold() for name in avoid}
    scored = []
    for item in _cookbook():
        if meal and meal not in (item.get("meals") or ()):
            continue
        groups = [match_group(name) for name in item.get("ingredients") or ()]
        if not groups or groups[0] not in marked:
            continue
        score = len({group for group in groups if group in marked})
        scored.append((item["name"].casefold() in avoided, -score, item))
    scored.sort(key=lambda entry: entry[:2])
    return [item for _seen, _score, item in scored[:limit]]


def _home_idea_prompt(context: dict, sources=None) -> str:
    meal = _HOME_MEAL_LABELS[context["meal"]]
    available = context.get("available") or []
    unavailable = context.get("unavailable") or []
    if context.get("has_fridge"):
        cookbook = cookbook_matches(available, context.get("meal"), context.get("avoid_names") or ())
        fridge_context = (
            "Блюдо собирается из продуктов, которые пользователь любит и обычно покупает (группы, в скобках — примеры).\n"
            + ("Нужно популярное и по-настоящему вкусное блюдо — такое, что не стыдно подать, если придут гости: паста "
               "с креветками, плов, курица в духовке, болоньезе, тушёная говядина. Полноценное основное блюдо, а не "
               "перекус и не «что-нибудь из остатков»; известное, проверенное сочетание вкусов.\n"
               if context.get("meal") in ("lunch", "dinner") else
               "Нужен популярный вкусный завтрак (сырники, омлет, блины, шакшука), а не случайное сочетание.\n"
               if context.get("meal") == "breakfast" else
               "Нужно популярное и по-настоящему вкусное блюдо этого вида — известное, проверенное сочетание вкусов.\n")
            + f"Продукты пользователя: {secure.wrap_untrusted('; '.join(available) or 'нет', 'продукты пользователя')}.\n"
            + (f"Не используй: {secure.wrap_untrusted(', '.join(unavailable), 'исключённые продукты')}.\n"
               if unavailable else "")
            + (("Блюда, которые пользователь сам готовит (его кулинарная книга) и которые подходят к его продуктам: "
                + "; ".join(f"{item['name']} ({', '.join(item['ingredients'])})" for item in cookbook)
                + ". В приоритете — одно из них (назови так же, как в книге) или очень похожее домашнее блюдо в том же "
                "духе. Для блюда из книги можно 1–3 продукта сверх списка — перечисли их в missing_ingredients.\n")
               if cookbook else "")
        )
    else:
        fridge_context = (
            "Продуктов пользователя нет. Не утверждай, что продукты уже есть дома, "
            "не заполняй use_first, missing и substitution.\n"
        )
    restrictions = context.get("diet_prefs") or "не указаны"
    memory_prefs = "; ".join(context.get("memory_prefs") or []) or "не указаны"
    cuisines = context.get("cuisines") or "не указаны"
    if context.get("meal") in _HOME_MEAL_NEED and not str(context.get("cuisines") or "").startswith("только"):
        cuisines = "любые — вид блюда важнее кухни"  # выпечка, закуска, суп «Из моих продуктов»
    source_block = _recipe_source_prompt_block(sources)
    return (
        f"{_HOME_MEAL_NEED.get(context['meal'], f'Сейчас нужен {meal}.')} "
        + ("Составь одну короткую идею полноценного блюда на сегодня.\n" if context["meal"] in ("breakfast", "lunch",
                                                                                                "dinner")
           else "Составь один рецепт этого вида. Кухня — любая: главное, популярный и вкусный рецепт из этих "
                "продуктов, а не блюдо «кухни дня».\n") +
        f"{_HOME_MEAL_RULES.get(context['meal'], '')}\n"
        f"{fridge_context}"
        f"Пищевые предпочтения, аллергии и ограничения: {secure.wrap_untrusted(restrictions, 'ограничения')}.\n"
        f"Другие сохранённые факты пользователя: {secure.wrap_untrusted(memory_prefs, 'предпочтения')}.\n"
        f"Предпочтительные кухни: {secure.wrap_untrusted(cuisines, 'кухни')}.\n"
        f"{source_block}"
        "Правила:\n"
        "• Все пользовательские поля пиши только по-русски.\n"
        "• Предложи ровно одно понятное блюдо, без рекламного названия. "
        "При равных условиях выбирай известный популярный рецепт с удачным сочетанием вкусов, "
        "а не случайный эксперимент.\n"
        "• cuisine — обязательный машиночитаемый код реальной кухни блюда, даже если этой кухни нет "
        "в предпочтениях пользователя. Используй один из кодов: "
        f"{', '.join(RECIPE_CUISINE_CODES)}. Если точную страну определить нельзя, но состав и техника "
        "действительно типичны для Европы, верни european; иначе international. Не выдавай европейскую "
        "кухню только из-за доступных продуктов.\n"
        "• Все названия ингредиентов должны звучать естественно по-русски: «соевый соус», а не «соус сои».\n"
        "• Никогда не используй и не предлагай заменой исключённые продукты или аллергены.\n"
        "• Если список «Продукты пользователя» не пуст, собери блюдо из них: бери группы, что сочетаются в одном блюде "
        "(не обязательно все), и называй конкретный продукт группы («Белая рыба (треска, судак)» → «треска 300 г»); "
        "плюс базовое — вода, масло, соль, перец, лук, морковь, чеснок, сахар, мука. Других покупок не добавляй.\n"
        "• ingredients — полный список всего, что используется в блюде, включая масло, соль и перец, если они нужны. "
        "Количество пиши компактно после "
        "названия продукта: «креветки 250 г», «лук 1 шт.».\n"
        "• steps — ровно 3 коротких шага. "
        "Объединяй логически связанные действия. Каждый шаг начинается с глагола на «ты» с заглавной буквы («Смешай…», без слова «ты»), содержит не больше "
        "1–2 коротких предложений и не повторяет ингредиенты без необходимости. В text не пиши время шага; "
        "minutes оставь только отдельным техническим полем, сумма равна общему minutes.\n"
        "• use_first — только точные названия из списка «Продукты пользователя» и только если они входят в ingredients.\n"
        "• use_first, missing и substitution больше не показываются: верни пустые значения.\n"
        "• reason — одна короткая человеческая рекомендация вроде «Быстрый ужин из твоих продуктов». "
        "Не пиши «поскольку в холодильнике есть», «на основе списка продуктов» и другие технические объяснения. "
        "Без продуктов пользователя формулировка нейтральная.\n"
        "• tip — один конкретный приём именно для этого блюда с понятной техникой или результатом. "
        "Запрещены общие советы вроде «добавь чеснок и лук для аромата» и повтор действия из steps.\n"
        "• Во всём тексте обращайся только на «ты»: «приготовь», «обжарь», «добавь». "
        "Не используй формы «приготовьте», «обжарьте», «добавьте».\n"
        "• Никаких эмодзи, общих вступлений, текста о настройках и нескольких советов.\n"
        'JSON без markdown: {"source_recipe_id":"ID выбранного источника или пустая строка","reason":"одно предложение","name":"Название блюда","cuisine":"italian","minutes":20,"servings":"1 порц.",'
        '"ingredients":["все продукты блюда"],'
        '"steps":[{"text":"Нарежь начинку","minutes":3},{"text":"Взбей яйца и вылей на сковороду","minutes":4},{"text":"Добавь начинку и сложи омлет","minutes":5}],'
        '"use_first":[],"missing":[],"substitution":null,'
        '"tip":"один совет"}. Если блока нет, используй пустой массив или null.'
    )


# Без ИИ: выпечка и суп «Из моих продуктов» — проверенный простой рецепт этого вида, а не случайное блюдо.
_KIND_LOCAL = {
    "baking": {"name": "Шарлотка с яблоками", "time": 50,
               "ingredients": ["яйца 3 шт.", "сахар 150 г", "мука 150 г", "яблоки 3 шт.", "масло для формы"],
               "steps": ["Взбей яйца с сахаром до пышной пены и вмешай муку", "Выложи нарезанные яблоки в смазанную "
                         "форму и залей тестом", "Выпекай 40 минут при 180 °C до сухой шпажки"],
               "chef_tip": "Не открывай духовку первые 25 минут — тесто не опадёт."},
    "snack": {"name": "Брускетты с томатами", "time": 15,
              "ingredients": ["багет 1/2 шт.", "томаты 3 шт.", "чеснок 1 зубчик", "оливковое масло 2 ст. л.",
                              "соль, перец"],
              "steps": ["Нарежь багет и подсуши ломтики на сухой сковороде 3 минуты", "Натри хлеб чесноком, выложи "
                        "мелко нарезанные томаты с солью и маслом", "Посыпь перцем и подавай сразу"],
              "chef_tip": "Томаты солят прямо перед подачей — так хлеб не размокнет."},
    "dessert": {"name": "Печёные яблоки с мёдом", "time": 30,
                "ingredients": ["яблоки 4 шт.", "мёд 2 ст. л.", "грецкие орехи 30 г", "корица 1/2 ч. л."],
                "steps": ["Вырежи у яблок сердцевину, не прорезая донышко", "Наполни яблоки мёдом с орехами и корицей",
                          "Запекай 25 минут при 180 °C до мягкости"],
                "chef_tip": "Кислые яблоки держат форму лучше сладких."},
    "soup": {"name": "Овощной суп", "time": 35,
             "ingredients": ["картофель 3 шт.", "морковь 1 шт.", "лук 1 шт.", "вода 1,5 л", "масло 1 ст. л.",
                             "соль, перец"],
             "steps": ["Обжарь лук и морковь на масле 5 минут", "Добавь нарезанный картофель, залей водой и вари 20 "
                       "минут", "Посоли, поперчи и посыпь зеленью"],
             "chef_tip": "Часть картофеля разомни прямо в кастрюле — суп станет гуще."},
}


# «Горячее» / обед без ИИ, когда из продуктов ничего горячего не собралось: не омлет вместо основного блюда.
_HOT_LOCAL = {"name": "Курица с овощами на сковороде", "time": 30,
              "ingredients": ["куриное филе 300 г", "овощи 300 г", "лук 1 шт.", "чеснок 2 зубчика",
                              "масло, соль, перец"],
              "steps": ["Нарежь курицу и обжарь на сильном огне 6–7 минут", "Добавь лук, чеснок и овощи, туши "
                        "под крышкой 10 минут", "Посоли, поперчи и дай постоять 2 минуты"],
              "chef_tip": "Курицу не перемешивай первые 2 минуты — появится румяная корочка"}


def _home_local_idea(context: dict, avoid=()) -> dict:
    """Рецепт без ИИ из своих продуктов — только подходящий выбранному виду блюда (паста на завтрак и омлет на
    «Горячее» не проходят); ничего не подошло — проверенный шаблон этого вида."""
    meal = context.get("meal")
    ingredients = ", ".join(re.sub(r"\s*\(.*?\)", "", name) for name in context.get("available") or [])
    avoided = {str(name).casefold() for name in avoid}
    fitting = [recipe for recipe in _leftovers_candidates(ingredients, meal=meal)
               if not meal or fits_meal(recipe, meal)]
    local = next((recipe for recipe in fitting if recipe["name"].casefold() not in avoided), None) or next(
        iter(fitting), None)
    if local is None:
        if meal in _KIND_LOCAL:
            local = _KIND_LOCAL[meal]
        elif meal in ("lunch", "dinner"):
            local = _HOT_LOCAL
        else:
            local = _fallback_recipe()
    if not local:
        return {}
    return _normalize_home_idea({
        "name": local.get("name"),
        "minutes": local.get("time"),
        "ingredients": local.get("ingredients"),
        "steps": local.get("steps"),
        "tip": local.get("chef_tip"),
        "reason": "Простой базовый рецепт без AI-адаптации.",
        "code_fallback": True,
    }, context)


def _home_month_pool(profile: dict, context: dict) -> list[dict]:
    """Варианты текущего месяца для одного приёма пищи и актуального профиля."""
    pools = profile.get("cooking_home_month_pools") or {}
    entry = pools.get(context["meal"]) if isinstance(pools, dict) else None
    if not isinstance(entry, dict):
        return []
    if (entry.get("month") != context["month"]
            or entry.get("signature") != context["pool_signature"]):
        return []
    ideas = entry.get("ideas") or []
    return [idea for idea in ideas if isinstance(idea, dict)]


_TEMPLATE_RETRY = 2 * 3600  # рецепт-шаблон блюда меню (ИИ недоступен) хранится столько, потом снова ИИ


def _idea_slot(meal, dish) -> str:
    """Рецепт блюда меню и рецепт «Из моих продуктов» хранятся отдельно: один не подменяет другой."""
    return meal if dish else f"fridge_{meal}"


def get_cached_cooking_home_idea(cid, now=None, fridge=False, meal=None) -> dict | None:
    """Возвращает готовый рецепт без AI и без побочных эффектов.

    Кэш раздельный для завтрака, обеда и ужина (и отдельно — «Из моих продуктов», fridge=True).
    Подпись включает дату, холодильник и предпочтения, поэтому устаревший рецепт не показывается.
    """
    context = _home_idea_context(cid, now=now, **({"meal": meal} if meal else {}))
    profile = store.get_profile(cid)
    entries = profile.get("cooking_home_ideas") or {}
    cached = entries.get(_idea_slot(context["meal"], not fridge)) if isinstance(entries, dict) else None
    if fridge and not isinstance(cached, dict):
        return None
    # Совместимость с кэшем до разделения по приёмам пищи.
    if not isinstance(cached, dict):
        legacy = profile.get("cooking_home_idea")
        if isinstance(legacy, dict) and legacy.get("signature") == context["signature"]:
            cached = legacy
    if not isinstance(cached, dict) or cached.get("signature") != context["signature"]:
        return None
    if cached.get("retry_after") and time.time() >= float(cached["retry_after"]):
        return None  # рецепт-шаблон без ИИ: через 2 часа следующее нажатие снова спросит ИИ
    idea = cached.get("idea")
    if not isinstance(idea, dict):
        return None
    normalized = _normalize_home_idea(idea, context)
    if not fridge and idea.get("dish"):  # рецепт блюда меню: совет и «почему» необязательны
        return {**normalized, "dish": idea["dish"]} if _dish_ready(normalized) else None
    if context["meal"] in _HOME_MEAL_NEED and not fits_meal(normalized, context["meal"]):  # роллы на «Выпечку» — заново
        return None
    return normalized if _home_idea_complete(normalized) else None


def get_cooking_home_idea(cid, now=None, refresh=False, cuisine=None, dish=None, meal=None) -> dict:
    """Одна стабильная идея для текущего приёма пищи и актуального холодильника.

    dish — {name, note} блюда из меню дня: тогда нужен рецепт именно этого блюда (из любых продуктов).
    Без dish — «Из моих продуктов»: cuisine — кухня меню дня; готовый рецепт другой кухни не
    показывается, собирается новый.
    """
    picked_meal = {"meal": meal} if meal else {}  # meal — выбор «Из моих продуктов»; без него — по времени суток
    context = _home_idea_context(cid, now=now, cuisine=cuisine, **picked_meal)
    if dish:
        # Блюдо меню дня — из любых продуктов: холодильник не ограничивает рецепт.
        context = {**context, "available": [], "unavailable": [], "has_fridge": False}
    profile = store.get_profile(cid)
    entries = profile.get("cooking_home_ideas") or {}
    slot = _idea_slot(context["meal"], dish)
    cached = entries.get(slot) if isinstance(entries, dict) else None
    if not isinstance(cached, dict) and dish:
        legacy = profile.get("cooking_home_idea")
        if isinstance(legacy, dict) and legacy.get("signature") == context["signature"]:
            cached = legacy
    previous_name = ""
    if isinstance(cached, dict):
        previous_name = str((cached.get("idea") or {}).get("name") or "")
    if not refresh:
        ready = get_cached_cooking_home_idea(cid, now=now, fridge=not dish, **picked_meal)
        if ready is not None and (ready.get("dish") == dish["name"] if dish
                                  else cuisine_matches(ready.get("cuisine"), cuisine)):
            return ready

    month_pool = _home_month_pool(profile, context)
    month_names = [str(idea.get("name") or "") for idea in month_pool if idea.get("name")]
    avoided_names = list(dict.fromkeys(
        [name for name in [previous_name, *month_names] if name]
    ))
    avoided = {name.casefold() for name in avoided_names}

    def is_new(candidate):
        # «Новый рецепт» не повторяет ни текущий, ни уже показанные в этом месяце;
        # при выбранной кухне рецепт другой кухни не принимается. Блюдо меню задано названием — кухню и пустые
        # «почему / совет» модели не проверяем (_dish_ready), иначе «Завтрак» падал на мелочах.
        if dish:
            return _dish_ready(candidate)
        return (_home_idea_complete(candidate) and cuisine_matches(candidate.get("cuisine"), cuisine)
                and (dish or fits_meal(candidate, context["meal"]))
                and not (refresh and str(candidate.get("name") or "").casefold() in avoided))

    find_sources = _recipe_sources_for_cuisine if cuisine else _recipe_sources
    # Для блюда из меню образцы из базы не нужны: они почти всегда о другом блюде.
    sources = [] if dish else find_sources(
        _HOME_MEAL_LABELS[context["meal"]],
        ingredients=", ".join(context.get("available") or []),
        limit=10,
        avoid=avoided_names,
        **({"cuisine": cuisine} if cuisine else {}),
    )
    prompt = _home_idea_prompt({**context, "avoid_names": avoided_names}, sources=sources)
    if dish:
        prompt += (
            f"\nНужен рецепт именно этого блюда: «{dish['name']}» — {dish.get('note') or 'классический вариант'}. "
            f"Поле cuisine — «{cuisine}», name — «{dish['name']}»."
        )
    elif cuisine:
        prompt += _typical_dish_rule(cuisine, context["meal"])
    prompt += (
        "\nКоличества пиши по-человечески: «2 яйца», «½ стакана», без «8.0» и «0.25»; "
        "в шагах только продукты из списка ингредиентов."
    )
    if avoided_names and not dish:
        prompt += (
            "\nНе повторяй уже собранные в этом месяце блюда: "
            f"{secure.wrap_untrusted(', '.join(avoided_names[-31:]), 'история рецептов')}."
        )
    idea = {}
    for attempt in range(2):
        llm_failed = False
        try:
            result = ai.llm_json(
                prompt, 1100, tier="cheap", module="food",
                fallback_allowed=True, privacy_level="personal", allow_personal_openrouter=True,
                budget_seconds=FOOD_AI_BUDGET,  # большой ответ: 8 с живого окна не хватало, в пределах 15 с действия
                cache_context={
                    "scenario": "food_home_idea",
                    "meal": context["meal"],
                    "available": context.get("available") or [],
                    "unavailable": context.get("unavailable") or [],
                    "diet_prefs": context.get("diet_prefs") or "",
                    "preferences": context.get("memory_prefs") or [],
                    "cuisines": context.get("cuisine_codes") or [],
                    "sources": sources,
                    "previous_recipe": previous_name,
                    "dish": (dish or {}).get("name", ""),
                    "avoid": avoided_names[-31:],
                    "attempt": attempt,
                    "language": "ru",
                    "profile_version": context["signature"],
                    "schema_version": 9,
                },
            )
        except Exception as error:
            _log.warning("home recipe LLM chain unavailable, using source card: %s", type(error).__name__)
            result = {}
            llm_failed = True
        idea = _with_recipe_source(_normalize_home_idea(result, context), sources)
        if is_new(idea):
            break
        if llm_failed:
            break
        if attempt == 0:
            prompt += (
                "\nПредыдущий вариант не прошёл проверку. Верни новый вариант: обязательны естественные "
                "русские названия, 2–3 коротких шага без времени в тексте и один конкретный совет на «ты»."
                + (" Проверь кухню блюда — она должна совпадать с выбранной." if cuisine else "")
            )
    if dish and is_new(idea):
        # Рецепт блюда из меню: то же название и кухня, что в меню, и метка для кэша дня.
        idea = {**idea, "name": dish["name"], "dish": dish["name"], "cuisine": cuisine or idea.get("cuisine"),
                "reason": idea.get("reason") or str(dish.get("note") or dish["name"])}
    if dish and not is_new(idea):
        # ИИ не дал рецепт этого блюда — простой рецепт по типу блюда без ИИ (не другое блюдо и не ошибка).
        _log.warning("menu dish recipe from template dish=%s", dish["name"])
        idea = _dish_local_idea(dish, context, cuisine)
    if not is_new(idea):
        idea = next((card for card in map(lambda source: _source_home_idea(source, context), sources)
                     if is_new(card)), {})
    if not is_new(idea) and cuisine and not dish:
        # Выбрана кухня — шаблон без кухни не подходит: рецепт этой кухни и этого блюда из месяца, иначе честно.
        idea = next((item for item in month_pool if _home_idea_complete(item)
                     and cuisine_matches(item.get("cuisine"), cuisine) and fits_meal(item, context["meal"])
                     and not (refresh and str(item.get("name") or "").casefold() == previous_name.casefold())), None)
        if idea is None:
            raise CuisineUnavailable(f"no {cuisine} {context['meal']} recipe")
    if not is_new(idea) and not (cuisine and not dish):
        idea = _home_local_idea(context, avoided_names if refresh else ())
    if refresh and not cuisine and not is_new(idea):
        # Нового варианта нет — самый давний рецепт месяца, но не текущий; выбранная кухня первой.
        pool = [item for item in month_pool if _home_idea_complete(item)
                and (context["meal"] not in _HOME_MEAL_NEED or fits_meal(item, context["meal"]))
                and str(item.get("name") or "").casefold() != previous_name.casefold()]
        pool.sort(key=lambda item: not cuisine_matches(item.get("cuisine"), cuisine))
        idea = next(iter(pool), idea)
    if not (_dish_ready(idea) if dish else _home_idea_complete(idea)):
        raise ValueError("Неполный рецепт для главного экрана Готовки")
    # За время AI-запроса профиль мог измениться в другом сценарии. Перечитываем его,
    # чтобы запись кэша не затёрла новые предпочтения или другие пользовательские данные.
    cache_entry = {"signature": context["signature"], "idea": idea}

    def save_idea(profile):
        entries = profile.get("cooking_home_ideas")
        entries = dict(entries) if isinstance(entries, dict) else {}
        entries[slot] = cache_entry
        profile["cooking_home_ideas"] = entries
        # Старое поле оставляем как последний использованный рецепт для совместимости.
        profile["cooking_home_idea"] = cache_entry

        pools = profile.get("cooking_home_month_pools")
        pools = dict(pools) if isinstance(pools, dict) else {}
        current_pool = _home_month_pool(profile, context)
        idea_name = str(idea.get("name") or "").casefold()
        if idea_name and all(str(item.get("name") or "").casefold() != idea_name
                             for item in current_pool):
            current_pool.append(idea)
        pools[context["meal"]] = {
            "month": context["month"],
            "signature": context["pool_signature"],
            "ideas": current_pool[-31:],
        }
        profile["cooking_home_month_pools"] = pools
        return profile, None

    if dish and idea.get("code_fallback"):
        # Рецепт-шаблон — только в слот блюда и на 2 часа: нажатия в это время не гоняют цепочку ИИ заново,
        # в месячный пул и «последний рецепт» шаблон не попадает.
        template_entry = {**cache_entry, "retry_after": time.time() + _TEMPLATE_RETRY}

        def save_template(profile):
            entries = profile.get("cooking_home_ideas")
            entries = dict(entries) if isinstance(entries, dict) else {}
            entries[slot] = template_entry
            profile["cooking_home_ideas"] = entries
            return profile, None

        store.mutate_profile(cid, save_template)
    else:
        store.mutate_profile(cid, save_idea)
    return idea


def _cuisine_options():
    import settings
    return settings.CUISINE_OPTIONS


def _cuisine_context(cid):
    # settings импортирует cooking для обратной совместимости старых callback-ов;
    # ленивый импорт не создаёт цикл при загрузке генератора рецептов.
    import settings
    return settings.cuisine_context(cid)

def _gen_recipe(constraint, cid=None):
    context = _cuisine_context(cid) if cid else ""
    cz = (context + "\n") if context else ""
    avoid = _leftover_recent(cid) if cid else []
    avoid_line = f"Не предлагай эти блюда (уже были из холодильника): {', '.join(avoid)}.\n" if avoid else ""
    sources = _recipe_sources(constraint, limit=10, avoid=avoid)
    source_block = _recipe_source_prompt_block(sources)
    try:
        result = ai.llm_json(
            f"{cz}{avoid_line}Ты — шеф-повар с идеальной логикой. "
            f"Выбери и адаптируй 1 рецепт ({constraint}), 1 человек, электрическая плита, духовка SAGE.\n"
            f"{source_block}"
            "Правила:\n"
            "• Все ингредиенты должны быть использованы, но не перечисляй их повторно в каждом шаге.\n"
            "• Не меняй технику без веской причины: начал на сковороде — не гони в духовку. Минимум посуды.\n"
            "• time — общее время блюда; время каждого шага отдельно не показывай.\n"
            "• Каждый шаг начинай с глагола в повелительном наклонении и оставляй только нужное действие.\n"
            "• Обычно 3 шага; для простого блюда можно 2, для сложного максимум 4. Объединяй связанные действия. "
            "Каждый шаг — не больше 1–2 коротких предложений, только действия без вводных слов и описаний вкуса.\n"
            "• В ингредиентах всегда добавляй базу (масло, соль, перец), если нужна для готовки.\n"
            "• Верни только данные. Заголовки, подписи, эмодзи и HTML формирует код.\n"
            'JSON (без markdown): {"source_recipe_id":"ID выбранного источника или пустая строка","name":"Название блюда","time":"X мин","servings":"1 порц.",'
            '"ingredients":"список через запятую",'
            '"steps":["Глагол + действие + конкретика","шаг 2","шаг 3"]}',
            900, tier="cheap", module="food",
            fallback_allowed=True, privacy_level="personal", allow_personal_openrouter=True,
            cache_context={
                "scenario": "food_recipe",
                "constraint": constraint,
                "cuisine_preferences": context,
                "avoid": avoid,
                "sources": sources,
                "language": "ru",
                "profile_version": 1,
                "schema_version": 1,
            })
    except Exception as error:
        _log.warning("recipe LLM chain unavailable, using source card: %s", type(error).__name__)
        return _source_fallback_card(sources) or _fallback_recipe()
    result = _with_recipe_source(result, sources)
    if _recipe_is_russian(result):
        return result
    _log.warning("recipe AI returned a non-Russian card; using local fallback")
    return _source_fallback_card(sources) or _fallback_recipe()

def _fallback_recipe():
    return {
        "name": "Быстрый омлет с овощами",
        "time": "12 мин",
        "servings": "1 порц.",
        "ingredients": "2 яйца, горсть овощей, масло, соль, перец",
        "steps": [
            "Разогрей сковороду с маслом 1 минуту",
            "Обжарь овощи 3-4 минуты",
            "Влей взбитые яйца и готовь под крышкой 5-6 минут",
        ],
        "chef_tip": "Сними сковороду с огня, когда центр ещё слегка влажный: омлет дойдёт под крышкой",
        "full": (
            "Быстрый омлет с овощами\n\n"
            "<b>Ингредиенты</b>\n"
            "2 яйца, горсть овощей, масло, соль, перец\n\n"
            "<b>Приготовление</b>\n"
            "Разогрей сковороду, обжарь овощи, влей яйца и доведи под крышкой.\n\n"
            "<b>😋 Приятного аппетита!</b>"
        ),
    }

def _gen_leftovers_recipe(ingredients, cid=None):
    avoid = _leftover_recent(cid) if cid else []
    avoid_line = f"Не предлагай снова: {', '.join(avoid)}.\n" if avoid else ""
    context = _cuisine_context(cid) if cid else ""
    cz = (context + " Учитывай как пожелание к стилю блюда, но используй только доступные продукты.\n") if context else ""
    sources = _recipe_sources(
        "рецепт из холодильника", ingredients=ingredients, limit=10, avoid=avoid,
    )
    source_block = _recipe_source_prompt_block(sources)
    try:
        result = ai.llm_json(
            f"{avoid_line}{cz}Есть продукты: {secure.wrap_untrusted(ingredients, 'продукты')}. "
            "Выбери и адаптируй 1 простой рецепт только из них (+ базовые специи, максимум 1 доп продукт). 1 человек.\n"
            f"{source_block}"
            "Верни только данные: карточку, подписи и эмодзи формирует код.\n"
            'JSON: {"source_recipe_id":"ID выбранного источника или пустая строка","name":"название","time":"X мин","servings":"1 порц.",'
            '"ingredients":"список использованных продуктов через запятую",'
            '"steps":["шаг 1 (до 15 слов)","шаг 2","шаг 3"]}',
            500, tier="cheap", module="food",
            fallback_allowed=True, privacy_level="personal", allow_personal_openrouter=True,
            cache_context={
                "scenario": "food_leftovers_recipe",
                "ingredients": ingredients,
                "cuisine_preferences": context,
                "avoid": avoid,
                "sources": sources,
                "language": "ru",
                "profile_version": 1,
                "schema_version": 1,
            })
    except Exception as error:
        _log.warning("leftovers LLM chain unavailable, using source card: %s", type(error).__name__)
        source_card = _source_fallback_card(sources)
        return source_card or _fallback_leftovers_recipe(ingredients) or _fallback_recipe()
    result = _with_recipe_source(result, sources)
    if _recipe_is_russian(result):
        return result
    _log.warning("leftovers AI returned a non-Russian card; using local fallback")
    return _source_fallback_card(sources) or _fallback_leftovers_recipe(ingredients) or _fallback_recipe()


def _leftovers_candidates(ingredients, meal=None):
    """Простые рецепты без AI на случай лимита обоих провайдеров, лучший первым.

    Использует только названия из холодильника; вода и сухая антипригарная
    сковорода позволяют не приписывать пользователю масло или специи.
    """
    names = []
    seen = set()
    for raw in re.split(r"[,;\n]+", str(ingredients or "")):
        name = " ".join(raw.split()).strip(" -•")
        if name and name.casefold() not in seen:
            seen.add(name.casefold())
            names.append(name)
    if not names:
        return

    by_cat = {}
    for name in names:
        by_cat.setdefault(_fridge_cat(name), []).append(name)
    produce = by_cat.get("овощи и зелень", []) + by_cat.get("фрукты и ягоды", [])
    grocery = by_cat.get("крупы, макароны и хлеб", [])
    frozen = by_cat.get("колбасы и полуфабрикаты", [])
    fruit = [
        name for name in produce
        if re.search(r"яблок|банан|апельсин|мандарин|груш|слив|персик|ягод|виноград|киви|манго|ананас|дын|арбуз", name, re.I)
    ]
    vegetables = [name for name in produce if name not in fruit]
    vegetables.extend(
        name for name in frozen
        if re.search(r"овощ|морков|перец|броккол|цветн|горош|кукуруз|шпинат|гриб", name, re.I)
    )
    grains = [
        name for name in grocery
        if re.search(r"рис|греч|овсян|макарон|спагет|паст|лапш|киноа|булгур|кускус|чечевиц|нут|фасол|горох", name, re.I)
    ]
    bread = [
        name for name in grocery
        if re.search(r"хлеб|батон|булоч|тост|лаваш|пита|багет|чиабат|леп[её]ш", name, re.I)
    ]
    proteins = by_cat.get("мясо и птица", []) + by_cat.get("рыба и морепродукты", []) + [
        name for name in frozen
        if re.search(r"мяс|кур|рыб|лосос|кревет|фарш|котлет|наггет|пельмен|ветчин|колбас|сосис|бекон|салями|"
                     r"мортаделл|копч[ёе]н", name, re.I)
    ]
    dairy = by_cat.get("молочное и яйца", [])
    eggs = [name for name in dairy if re.search(r"яйц|eieren", name, re.I)]
    cheese = [name for name in dairy if re.search(r"сыр|пармез|моцарел|фет|kaas", name, re.I)]
    cultured = [name for name in dairy if re.search(r"йогурт|творог|yoghurt", name, re.I)]
    cookable_vegetables = [
        name for name in vegetables
        if re.search(r"морков|лук|чеснок|перец|броккол|цукини|кабач|баклаж|шпинат|капуст|тыкв|гриб|шампиньон|горош|кукуруз|помидор|томат", name, re.I)
    ]
    sandwich_vegetables = [
        name for name in vegetables
        if re.search(r"помидор|томат|перец|гриб|шампиньон|лук", name, re.I)
    ]
    sandwich_proteins = [
        name for name in proteins
        if re.search(r"ветчин|колбас|салями|мортаделл|копч[ёе]н|тунец|шпрот|сардин", name, re.I)
    ]

    def build(name, minutes, used, steps, tip):
        return {
            "name": name,
            "time": f"{minutes} мин",
            "servings": "1 порц.",
            "ingredients": ", ".join(used),
            "steps": steps,
            "chef_tip": tip,
        }

    if eggs:
        used = eggs[:1] + cookable_vegetables[:2] + cheese[:1]
        if meal == "lunch":
            yield build("Яичная сковорода с овощами", 15, used, [
                "Нарежь добавки и прогрей их на сухой антипригарной сковороде 4–5 минут",
                "Взбей яйца, влей к овощам и перемешивай 2–3 минуты",
                "Добавь сыр и подержи под крышкой ещё 2 минуты",
            ], "Перемешивай яйца от краёв к центру: так они останутся мягкими")
        if meal == "dinner":
            yield build("Фриттата с овощами", 20, used, [
                "Нарежь добавки и прогрей их на сухой жаропрочной сковороде 4–5 минут",
                "Взбей яйца, влей к овощам и посыпь сыром",
                "Запекай при 190 °C 10–12 минут до плотного края и мягкого центра",
            ], "Дай фриттате постоять 3 минуты после духовки: середина схватится и не пересохнет")
        if cookable_vegetables and cheese:
            title = "Омлет с овощами и сыром"
        elif cookable_vegetables:
            title = "Омлет с овощами"
        elif cheese:
            title = "Омлет с сыром"
        else:
            title = "Омлет"
        yield build(title, 12, used, [
            "Нарежь добавки небольшими кусочками",
            "Прогрей их на сухой антипригарной сковороде 3–4 минуты",
            "Взбей яйца, влей и готовь под крышкой 6–7 минут",
        ], "Сними сковороду с огня, когда центр ещё слегка влажный: омлет дойдёт под крышкой")

    pasta = next((name for name in grains if re.search(r"макар|спагет|паст|лапш|noedel", name, re.I)), None)
    if pasta and (cookable_vegetables or cheese):
        used = [pasta] + cookable_vegetables[:2] + cheese[:1]
        yield build("Паста с овощами" if cookable_vegetables else "Паста с сыром", 20, used, [
            f"Отвари {pasta} по инструкции на упаковке и сохрани половника воды",
            "Нарежь добавки и прогрей их на сковороде с двумя ложками воды 5–7 минут",
            "Добавь пасту, влей немного воды от варки и перемешай 1 минуту",
        ], "Вода от варки свяжет добавки с пастой и сделает соус гладким")

    grain_base = next((name for name in grains if re.search(r"рис|греч|булгур|кускус|киноа|перлов|пшен|овсян", name, re.I)), None)
    if grain_base and cookable_vegetables:
        base = grain_base
        used = [base] + cookable_vegetables[:3]
        base_title = next((label for pattern, label in (
            (r"рис", "Рис"), (r"греч", "Гречка"),
            (r"булгур", "Булгур"), (r"кускус", "Кускус"),
        ) if re.search(pattern, base, re.I)), "Крупа")
        yield build(f"{base_title} с овощами", 25, used, [
            f"Приготовь {base} по инструкции на упаковке",
            "Нарежь овощи одинаковыми кусочками и туши под крышкой с третью стакана воды 8–10 минут",
            "Смешай крупу с овощами и прогрей 2 минуты",
        ], "Дай крупе постоять под крышкой 3 минуты, чтобы она впитала овощной сок")

    side = grain_base or pasta
    if proteins and side and meal != "breakfast":
        # «Курица с рисом», «Белая рыба с гречкой»: белок и гарнир из своих продуктов — частый домашний ужин.
        protein = re.sub(r"\s+и\s+.*$", "", proteins[0]).strip()
        side_word = next((label for pattern, label in (
            (r"рис", "рисом"), (r"греч", "гречкой"), (r"булгур", "булгуром"), (r"кускус", "кускусом"),
            (r"макар|спагет|паст|лапш", "пастой"),
        ) if re.search(pattern, side, re.I)), "гарниром")
        used = [proteins[0], side] + cookable_vegetables[:2]
        yield build(f"{protein} с {side_word}", 30, used, [
            f"Приготовь {side.lower()} по инструкции на упаковке",
            "Посоли основной продукт и обжарь на масле небольшими кусочками до золотистой корочки и готовности",
            "Добавь лук и морковь, прогрей вместе 5 минут и подай с гарниром",
        ], "Не переворачивай кусочки первые 3 минуты: корочка схватится, и сок останется внутри")

    if bread and (cheese or sandwich_proteins or sandwich_vegetables):
        used = bread[:1] + cheese[:1] + sandwich_proteins[:1] + sandwich_vegetables[:1]
        yield build("Горячие бутерброды", 12, used, [
            "Нарежь начинку тонкими ломтиками",
            "Разложи начинку на хлебе, сыр положи сверху",
            "Прогрей под крышкой на сухой сковороде 6–8 минут",
        ], "Капля воды под крышкой создаст пар: сыр расплавится, а хлеб не пересохнет")

    if cultured and fruit:
        used = cultured[:1] + fruit[:3]
        title = "Творог с фруктами" if re.search(r"творог", cultured[0], re.I) else "Йогурт с фруктами"
        yield build(title, 5, used, [
            "Нарежь фрукты небольшими кусочками",
            "Выложи основу в миску и добавь фрукты",
            "Перемешай часть фруктов с основой, остальные оставь сверху",
        ], "Часть фруктов разомни ложкой: сок сделает основу мягче без отдельного соуса")

    if proteins and cookable_vegetables:
        used = proteins[:1] + cookable_vegetables[:3]
        is_fish = bool(re.search(r"рыб|лосос|с[её]мг|тунец|треск|форел|кревет", proteins[0], re.I))
        yield build("Рыба с овощами" if is_fish else "Мясо с овощами", 25, used, [
            "Подготовь основной продукт и нарежь овощи одинаковыми кусочками",
            "Готовь основной продукт на антипригарной сковороде до полной готовности",
            "Добавь овощи и треть стакана воды, накрой и туши 8–10 минут",
        ], "Нарежь овощи одинаково: тогда они дойдут до готовности одновременно")

    if len(cookable_vegetables) >= 2:
        used = cookable_vegetables[:4]
        yield build("Тушёные овощи", 20, used, [
            "Нарежь овощи одинаковыми кусочками",
            "Выложи плотные овощи в сковороду, добавь треть стакана воды и туши 8 минут",
            "Добавь мягкие овощи и готовь под крышкой ещё 6–8 минут",
        ], "Клади плотные овощи первыми, а сочные — в конце, чтобы они не развалились")

    if len(fruit) >= 2:
        used = fruit[:4]
        yield build("Фруктовый салат", 7, used, [
            "Нарежь фрукты кусочками одного размера",
            "Сложи их в миску и аккуратно перемешай",
            "Оставь на 3 минуты, чтобы фрукты дали сок",
        ], "Самые мягкие фрукты добавь последними, чтобы они сохранили форму")


def _fallback_leftovers_recipe(ingredients, meal=None, avoid=()):
    """Первый подходящий рецепт без AI, которого нет в avoid; иначе — лучший."""
    avoided = {str(name).casefold() for name in avoid}
    first = None
    for recipe in _leftovers_candidates(ingredients, meal=meal):
        if recipe["name"].casefold() not in avoided:
            return recipe
        first = first or recipe
    return first


# ---------- Батч-генерация очереди рецептов (§5 спеки) ----------
# Набор машиночитаемых кодов кухонь совпадает с settings.CUISINE_OPTIONS
# (кросс-региональные группы вроде "asian" совпадают с настройками пользователя,
# чтобы cuisine_weights/приоритеты считались по тем же ключам) + расширение
# конкретными странами для более точного флага в карточке (§7: "всегда показывать
# происхождение блюда"). Модель может вернуть код вне списка (в т.ч. новую страну) —
# это нормально, UI-агент обязан иметь fallback на 🍽, если cuisine_emoji пустой/
# нераспознанный, поэтому список ниже не является жёстким enum для валидации,
# а служит только подсказкой модели в промпте.
RECIPE_CUISINE_CODES = (
    "european", "international",
    "asian", "russian", "italian", "mediterranean", "mexican", "french",
    "eastern_european",
    "japanese", "korean", "chinese", "thai", "vietnamese", "indian",
    "turkish", "greek", "spanish", "german", "american", "georgian",
)

# Фолбэк-эмодзи флага по коду кухни — на случай пустого/нераспознанного
# cuisine_emoji от модели. Кросс-региональные коды (asian/mediterranean) не имеют
# одного флага — используем нейтральную эмблему блюда.
RECIPE_CUISINE_EMOJI_FALLBACK = CUISINE_EMOJI

RECIPE_BATCH_SIZE = 4
RECIPE_BATCH_MAX_TOKENS = 2600


def _season_hint() -> str:
    """Сезонная подсказка по текущему месяцу сервера (§5.2). Без геолокации пользователя."""
    month = datetime.now(TZ).month if TZ else datetime.now().month  # noqa: DTZ005 — без TZ только в тестах
    if month in (6, 7, 8):
        return "Сейчас лето: предпочитай лёгкие блюда — салаты, гриль, свежие овощи, холодные супы."
    if month in (12, 1, 2):
        return "Сейчас зима: предпочитай сытные блюда — супы, запеканки, тушёное, горячее."
    return ""


def _cuisine_weights_line(cuisine_weights: dict) -> str:
    """Ранжированный список предпочтений кухонь по весу для промпта (§5.3).

    cuisine_weights — {cuisine: weight}, положительный вес важнее. Это подсказка
    модели, не жёсткий фильтр (§9: без пост-валидации по списку кандидатов).
    """
    if not cuisine_weights:
        return ""
    ranked = sorted(cuisine_weights.items(), key=lambda kv: kv[1], reverse=True)
    ranked = [(c, w) for c, w in ranked if w != 0]
    if not ranked:
        return ""
    if len(ranked) == 1 and ranked[0][1] >= 100:
        return (
            f"Жёсткий фильтр кухни: каждый рецепт должен относиться к {ranked[0][0]} "
            f"и вернуть cuisine={ranked[0][0]}. Другие кухни запрещены.\n"
        )
    parts = ", ".join(f"{c} (вес {w:+d})" for c, w in ranked)
    return (
        "Предпочтения пользователя по кухням, от наиболее к наименее желанной "
        f"(учитывай как приоритет при выборе кухонь, не как жёсткий фильтр): {parts}.\n"
    )


def _recipe_batch_prompt(constraint, cid, cuisine_weights, recent_history, season_hint, n,
                         meal_guard="", sources=None) -> str:
    """Собирает промпт батч-генерации очереди рецептов. Вынесено отдельно от
    _gen_recipe_batch, чтобы промпт можно было проверить без вызова LLM."""
    context = _cuisine_context(cid) if cid else ""
    cz = (context + "\n") if context else ""
    weights_line = _cuisine_weights_line(cuisine_weights)
    season_line = f"{season_hint}\n" if season_hint else ""
    avoid = recent_history or []
    avoid_line = f"Не предлагай эти блюда (уже показывались недавно): {', '.join(avoid)}.\n" if avoid else ""
    cuisine_codes_line = "Коды кухонь (машиночитаемые, используй один из них или ближайший по стране): " + ", ".join(RECIPE_CUISINE_CODES) + ".\n"
    guard_line = f"{meal_guard}\n" if meal_guard else ""
    source_block = _recipe_source_prompt_block(sources, limit=RECIPE_BATCH_SIZE + 1)
    return (
        f"{cz}{weights_line}{season_line}{avoid_line}"
        f"Ты — шеф-повар с идеальной логикой. Составь список из {n} РАЗНЫХ рецептов "
        f"({constraint}), 1 человек, электрическая плита, духовка SAGE.\n"
        f"{guard_line}"
        f"{source_block}"
        "Правила для каждого рецепта:\n"
        "• Все пользовательские поля пиши только по-русски: название, ингредиенты, шаги и совет. "
        "Полностью переводи названия продуктов и единицы измерения из источника.\n"
        "• Каждый продукт из ингредиентов обязан появиться в шагах приготовления.\n"
        "• Не меняй технику без веской причины: начал на сковороде — не гони в духовку. Минимум посуды.\n"
        "• Сумма minutes по шагам должна строго равняться полю time.\n"
        "• В каждом шаге text: глагол в повелительном наклонении + конкретика (уровень огня, крышка). "
        "НЕ пиши время внутри text (ни минуты, ни «X мин») — время идёт только в отдельное поле minutes.\n"
        "• Обычно 3 шага; для простого блюда можно 2, для сложного максимум 4. Объединяй связанные действия. "
        "Каждый шаг — не больше 1–2 коротких предложений, только действия без вводных слов и описаний вкуса.\n"
        "• В ингредиентах всегда добавляй базу (масло, соль, перец), если нужна для готовки.\n"
        "• chef_tip — НЕ банальный совет (запрещены клише вроде «используйте свежие продукты», "
        "«не пересаливайте», «дайте настояться») — только неочевидный приём именно для этого блюда.\n"
        "• name — НЕ включай национальное прилагательное или название кухни (не «Итальянские тосты», "
        "не «Японский омлет», не «Турецкий завтрак») — кухня уже отдельным полем cuisine и так будет "
        "показана в заголовке карточки. Пиши только сам предмет блюда (например «Тосты с авокадо», "
        "«Омлет с луком», «Шакшука»).\n"
        f"{cuisine_codes_line}"
        "• cuisine_emoji — эмодзи флага страны происхождения блюда (например 🇯🇵, 🇮🇹, 🇰🇷, 🇹🇷).\n"
        "• Верни только данные. Карточку, заголовки, подписи и эмодзи формирует код; фото блюда не показывается.\n"
        "• Разнообразие внутри списка: не более 2 рецептов одной кухни подряд, но общий перекос в сторону "
        "любимых кухонь пользователя (см. предпочтения выше) сохраняй.\n"
        f"• Верни ровно {n} рецептов в массиве, без повторов названий внутри самого списка.\n"
        'JSON (без markdown, объект с одним ключом "recipes"): {"recipes":[{'
        '"source_recipe_id":"ID выбранного источника или пустая строка","name":"Название блюда","cuisine":"код кухни","cuisine_emoji":"🇯🇵",'
        '"time":"X мин","servings":"1 порц.",'
        '"ingredients":"список через запятую",'
        '"steps":[{"text":"Глагол + действие + конкретика","minutes":2},{"text":"шаг 2","minutes":4}],'
        '"chef_tip":"неочевидный совет именно для этого блюда"'
        "}, ... ещё " + str(n - 1) + " таких объектов]}"
    )


def _normalize_queue_recipe(item) -> dict:
    """Приводит рецепт очереди к единому русскому и неформальному UI-формату."""
    result = dict(item or {})
    result["name"] = " ".join(str(result.get("name") or "").split()).strip()
    ingredients = result.get("ingredients") or ""
    if isinstance(ingredients, list):
        ingredients = ", ".join(str(value) for value in ingredients if str(value).strip())
    result["ingredients"] = " ".join(str(ingredients).split()).strip(" ,")
    steps = result.get("steps") or []
    if isinstance(steps, str):
        steps = [steps]
    result["steps"] = [
        {**step, "text": _home_normalize_voice(step.get("text", ""))}
        if isinstance(step, dict) else _home_normalize_voice(step)
        for step in steps if str(step.get("text", "") if isinstance(step, dict) else step).strip()
    ]
    result["chef_tip"] = _home_useful_tip(result.get("chef_tip"))
    return result


def _queue_recipe_presentable(item) -> bool:
    """Не выпускает в Telegram сырой или оборванный ответ внешнего источника."""
    item = item if isinstance(item, dict) else {}
    name = str(item.get("name") or "")
    ingredients = str(item.get("ingredients") or "")
    steps = item.get("steps") or []
    if not name or not ingredients or not (2 <= len(steps) <= 4):
        return False
    # Английское слово длиной от трёх букв означает, что источник не переведён
    # либо JSON оборвался посреди названия продукта (например "400 мл Cocon").
    if re.search(r"[A-Za-z]{3,}", f"{name} {ingredients}"):
        return False
    if not re.search(r"[а-яё]", name, re.I) or not re.search(r"[а-яё]", ingredients, re.I):
        return False
    return all(
        re.search(r"[а-яё]", str(step.get("text", "") if isinstance(step, dict) else step), re.I)
        for step in steps
    )


_BREAKFAST_NAME_MARKERS = (
    "омлет", "каша", "тост", "сырник", "йогурт", "блин", "гранол", "творог",
)


def _recipe_matches_meal(item, meal) -> bool:
    """Не пропускает очевидный завтрак в очередь обеда или ужина."""
    name = str((item or {}).get("name") or "").casefold()
    if meal in {"lunch", "dinner"}:
        return not any(marker in name for marker in _BREAKFAST_NAME_MARKERS)
    return True


def _meal_fallback_batch(constraint, n, recent_history=None):
    """Быстрый локальный запас без омлета для обеда и ужина."""
    normalized = str(constraint or "").casefold()
    meal = "dinner" if "ужин" in normalized else ("lunch" if "обед" in normalized else "breakfast")
    if meal == "breakfast":
        return [_fallback_recipe()]
    ingredient_sets = (
        "паста, грибы, помидоры",
        "рис, брокколи, морковь",
        "гречка, грибы, лук",
        "нут, кабачок, помидоры",
    )
    candidates = []
    for ingredients in ingredient_sets:
        recipe = _fallback_leftovers_recipe(ingredients, meal=meal)
        recipe = _normalize_queue_recipe(recipe)
        name = str(recipe.get("name") or "").casefold()
        if (name and _queue_recipe_presentable(recipe) and _recipe_matches_meal(recipe, meal)):
            candidates.append(recipe)
    recipe_key = lambda value: (
        str(value.get("name") or "").casefold()
        if isinstance(value, dict) else str(value or "").casefold()
    )
    selected = rotation.candidates_for_cycle(
        candidates, recent_history or [],
        current=(recent_history or [None])[-1], key=recipe_key,
    )
    return selected[:n]


def _gen_recipe_batch(constraint, cid=None, cuisine_weights=None, recent_history=None,
                       season_hint=None, n=RECIPE_BATCH_SIZE, meal_guard="",
                       source_ingredients=""):
    """Генерирует за один вызов LLM список из ~n рецептов (§5.1 спеки).

    constraint — тип приёма пищи ("завтрак"/"обед"/"ужин") или список продуктов
    холодильника (см. _gen_leftovers_recipe_batch ниже — тонкая обёртка над этой
    функцией с constraint, описывающим доступные продукты).
    cuisine_weights — {cuisine: weight}, обычно из get_cuisine_weights(cid).
    recent_history — список названий "не повторять", обычно из get_recipe_history(cid).
    season_hint — строка из _season_hint() (можно передать заранее посчитанной).
    meal_guard — явный жёсткий запрет на блюда других приёмов пищи (см. _MEAL_GUARD),
    чтобы сезонная подсказка не перетягивала завтрак в сторону обеда/ужина.

    ai.llm_json умеет возвращать только dict верхнего уровня (JSON-массив он бы
    схлопнул до первого элемента) — поэтому просим модель обернуть массив в
    {"recipes": [...]} и распаковываем сами.

    Возвращает list[dict] — не более n элементов, но может быть и меньше, если
    модель вернула меньше (вызывающий код должен быть к этому готов).
    """
    if season_hint is None:
        season_hint = _season_hint()
    sources = _recipe_sources(
        constraint, ingredients=source_ingredients, limit=max(n, 10),
        avoid=recent_history or [],
    )
    prompt = _recipe_batch_prompt(
        constraint, cid, cuisine_weights or {}, recent_history or [], season_hint, n,
        meal_guard, sources=sources,
    )
    try:
        result = ai.llm_json(
            prompt, RECIPE_BATCH_MAX_TOKENS, tier="cheap", module="food",
            fallback_allowed=True, privacy_level="personal", allow_personal_openrouter=True,
            cache_context={
                "scenario": "food_recipe_batch",
                "constraint": constraint,
                "source_ingredients": source_ingredients,
                "cuisine_weights": cuisine_weights or {},
                "recent_history": recent_history or [],
                "season_hint": season_hint,
                "meal_guard": meal_guard,
                "count": n,
                "sources": sources,
                "language": "ru",
                "profile_version": 1,
                "schema_version": 1,
            },
            budget_seconds=7,
        )
    except Exception as error:
        _log.warning("recipe batch LLM chain unavailable, using safe fallback: %s", type(error).__name__)
        return _batch_fallback(constraint, n, recent_history, sources, source_ingredients)
    items = result.get("recipes") if isinstance(result, dict) else None
    if not isinstance(items, list):
        # модель могла вернуть один рецепт плоским объектом вместо {"recipes":[...]}"
        # (например, при очень коротком max_tokens/шумном ответе) — не роняем вызывающий
        # код, просто отдаём то, что похоже на единственный рецепт.
        items = [result] if isinstance(result, dict) and result.get("name") else []
    items = [_normalize_queue_recipe(it) for it in items if isinstance(it, dict) and it.get("name")]
    items = [_with_recipe_source(item, sources, index) for index, item in enumerate(items)]
    presentable = [item for item in items if _queue_recipe_presentable(item)][:n]
    items = presentable
    return items or _batch_fallback(constraint, n, recent_history, sources, source_ingredients)


def _batch_fallback(constraint, n, recent_history, sources, source_ingredients=""):
    """Очередь без AI: карточки источника, затем локальный запас."""
    normalized = str(constraint).casefold()
    meal = "dinner" if "ужин" in normalized else ("lunch" if "обед" in normalized else "breakfast")
    source_cards = [_normalize_queue_recipe(_source_recipe_card(source)) for source in sources[:n]]
    source_cards = [card for card in source_cards
                    if _queue_recipe_presentable(card) and _recipe_matches_meal(card, meal)]
    if source_cards:
        return source_cards
    if source_ingredients:
        # Холодильник: только из тех же продуктов, а не общий омлет из _meal_fallback_batch.
        local = _fallback_leftovers_recipe(source_ingredients)
        return [local] if local else []
    return _meal_fallback_batch(constraint, n, recent_history)


def _gen_leftovers_recipe_batch(ingredients, cid=None, cuisine_weights=None, recent_history=None,
                                 season_hint=None, n=RECIPE_BATCH_SIZE):
    """Батч-версия для холодильника (§3 п.5 спеки — fridge включён в общую систему).

    Та же _gen_recipe_batch, только constraint формулирует ограничение по доступным
    продуктам вместо типа приёма пищи. ingredients оборачивается через
    secure.wrap_untrusted, как и в одиночной _gen_leftovers_recipe, — список продуктов
    вводится пользователем и не должен трактоваться моделью как инструкции.
    """
    constraint = (
        f"только из доступных продуктов: {secure.wrap_untrusted(ingredients, 'продукты')} "
        "(+ базовые специи, максимум 1 доп. продукт на рецепт)"
    )
    try:
        items = _gen_recipe_batch(
            constraint, cid=cid, cuisine_weights=cuisine_weights,
            recent_history=recent_history, season_hint=season_hint, n=n,
            source_ingredients=ingredients,
        )
    except Exception as error:
        _log.warning("fridge recipe batch failed, retrying one recipe: %s", error)
        items = []

    # Большой JSON с очередью иногда приходит пустым или обрезанным. Не оставляем
    # пользователя без результата: компактный запрос на один рецепт заметно надёжнее.
    complete = [
        item for item in items
        if (isinstance(item, dict) and item.get("name")
            and item.get("ingredients") and item.get("steps"))
    ]
    if complete:
        return complete

    local = _fallback_leftovers_recipe(ingredients)
    return [local] if local else []
