"""Batch 2: 30 new trend cards for the Russian audience (ids 101-130 -> refs launch-101 ... launch-130).
(id, slug, title, category, badge, model, refs, ratio, description, prompt)
refs > 0: the card asks the user for 1 photo (the importer adds the identity note); model keys are catalog keys.
Video-style scenes are published as cinematic image keyframes (trend cards are image-only today); the description tells the user to animate them in Veo 3.1 / Kling."""

T = [
 # --- портреты и смена образа
 (101, "portrait-studio", "Студийный портрет как с обложки", "Портреты", "Nano Banana 3", "banana3", 1, "3:4",
  "Журнальный студийный портрет с мягким светом.", "Premium studio magazine portrait of the person from the photo, soft rim light, neutral warm backdrop, sharp eyes, natural skin texture, 85mm, editorial retouch."),
 (102, "hair-bob", "Новая причёска: каре", "Смена образа", "Nano Banana 3", "banana3", 1, "3:4",
  "Примерьте стильное каре, остальное не меняется.", "Change only the hairstyle of the person in the photo to a sleek chin-length bob, keep face, skin, clothes and background unchanged, photorealistic."),
 (103, "hair-color", "Новый цвет волос", "Смена образа", "Nano Banana 3", "banana3", 1, "3:4",
  "Платиновый блонд, медный или пепельный — на ваш выбор.", "Recolor the hair of the person in the photo to a rich copper-red shade with natural highlights, keep the face, style and background unchanged, photorealistic."),
 (104, "business-headshot", "Деловой портрет для резюме", "Портреты", "Nano Banana 3", "banana3", 1, "4:5",
  "Аккуратный деловой кадр для LinkedIn и hh.ru.", "Professional corporate headshot of the person from the photo, dark blazer, light grey seamless background, soft key light, confident natural smile, high detail."),
 (105, "anime-self", "Вы в стиле аниме", "Аниме и арт", "Nano Banana 3", "banana3", 1, "3:4",
  "Аниме-версия вашего портрета с узнаваемыми чертами.", "Redraw the person from the photo as a high-quality anime character, clean line art, cel shading, vivid background glow, recognisable face and hair."),
 (106, "film-noir", "Чёрно-белое кино 50-х", "Портреты", "Nano Banana 3", "banana3", 1, "4:5",
  "Нуар-портрет с драматичным светом.", "Black and white film-noir portrait of the person from the photo, hard side light, venetian blind shadows, 1950s styling, film grain."),
 (107, "family-card", "Семейная новогодняя открытка", "Открытки", "Nano Banana 3", "banana3", 1, "4:5",
  "Тёплая зимняя открытка с вашим фото.", "Cozy Russian New Year greeting card: the people from the photo in knitted sweaters by a decorated fir tree, warm lights, snow outside the window, soft bokeh, no text."),
 # --- предметная съёмка для маркетплейсов
 (108, "product-white", "Товар на белом фоне", "Маркетплейсы", "FLUX 3.1", "flux31", 1, "1:1",
  "Чистая карточка товара для Wildberries и Ozon.", "Clean e-commerce product photo of the item from the photo on a pure white background, soft shadow, crisp edges, evenly lit, centered, catalog quality."),
 (109, "product-lifestyle", "Товар в интерьере", "Маркетплейсы", "FLUX 3.1", "flux31", 1, "4:5",
  "Лайфстайл-кадр: товар в уютной сцене.", "Lifestyle product shot: the item from the photo on a wooden table in a bright Scandinavian living room, morning light, shallow depth of field, natural props."),
 (110, "product-infographic", "Премиум-фон для карточки", "Маркетплейсы", "Nano Banana Pro", "banana_pro", 1, "3:4",
  "Тёмный глянцевый фон и подсветка для витрины.", "Premium advertising shot of the item from the photo on a dark glossy surface with reflections, dramatic rim lights, subtle colored smoke, space for text at the top."),
 (111, "cosmetics", "Косметика: стеклянный подиум", "Маркетплейсы", "FLUX 3.1", "flux31", 1, "4:5",
  "Флакон на стеклянном подиуме с каплями воды.", "Beauty product photography of the bottle from the photo on a glass pedestal with water droplets and soft pastel gradient background, luxury skincare ad."),
 (112, "food-menu", "Блюдо для меню и доставки", "Еда", "FLUX 3.1", "flux31", 0, "1:1",
  "Аппетитный фуд-кадр для ресторана.", "Appetizing top-down food photo of a Russian borscht with sour cream and dill in a ceramic bowl on a rustic table, steam, natural window light, editorial food styling."),
 (113, "jewelry", "Украшения в макро", "Маркетплейсы", "FLUX 3.1", "flux31", 1, "1:1",
  "Блеск металла и камней крупным планом.", "Macro jewelry photo of the piece from the photo on black velvet, sparkling highlights, shallow depth of field, luxury catalog look."),
 # --- интерьер
 (114, "interior-scandi", "Интерьер в скандинавском стиле", "Интерьер", "Nano Banana 3", "banana3", 1, "4:3",
  "Перестройте комнату по фото в скандинавском стиле.", "Redesign the room from the photo in a modern Scandinavian style: light oak floor, white walls, linen textiles, plants, keep the room layout and windows, photorealistic interior render."),
 (115, "interior-loft", "Лофт из обычной комнаты", "Интерьер", "Nano Banana 3", "banana3", 1, "4:3",
  "Кирпич, металл и тёплый свет.", "Transform the room from the photo into an industrial loft: brick wall, black metal frames, warm pendant lights, concrete floor, keep the geometry, photorealistic."),
 (116, "kids-room", "Детская мечты", "Интерьер", "Nano Banana 3", "banana3", 1, "4:3",
  "Яркая безопасная детская по вашей планировке.", "Redesign the room from the photo as a cheerful kids bedroom: pastel walls, playful shelves, play tent, soft rug, keep the layout, photorealistic interior."),
 (117, "facade", "Дом после ремонта", "Интерьер", "Nano Banana 3", "banana3", 1, "16:9",
  "Обновлённый фасад и аккуратный двор.", "Renovate the house from the photo: fresh facade paint, new roof, tidy garden path and lights at golden hour, keep the building shape, photorealistic."),
 # --- реставрация фото
 (118, "restore-old", "Реставрация старого фото", "Реставрация", "Nano Banana Pro", "banana_pro", 1, "3:4",
  "Уберёт царапины и вернёт резкость семейному снимку.", "Restore the old damaged photo: remove scratches, folds and stains, recover fine details and natural skin tones, keep every face identical, sharp high-resolution result."),
 (119, "colorize", "Раскрасить чёрно-белое фото", "Реставрация", "Nano Banana Pro", "banana_pro", 1, "3:4",
  "Естественные цвета для архивных снимков.", "Colorize the black and white photo with realistic natural colors for skin, clothes and surroundings of its era, keep all details and faces unchanged."),
 (120, "passport-fix", "Фото на документы", "Реставрация", "Nano Banana 3", "banana3", 1, "3:4",
  "Ровный фон, свет и пропорции для документов.", "Turn the portrait into a clean ID-style photo: plain light background, frontal pose, even lighting, neutral expression, keep the face unchanged."),
 # --- 3D, стикеры
 (121, "figurine-3d", "3D-фигурка из вас", "3D и стикеры", "Nano Banana 3", "banana3", 1, "1:1",
  "Коллекционная фигурка на подставке.", "Turn the person from the photo into a collectible 3D vinyl figurine on a round base inside a toy packaging box, studio lighting, glossy details."),
 (122, "sticker-pack", "Лист стикеров для Telegram", "3D и стикеры", "Nano Banana 3", "banana3", 1, "1:1",
  "Набор из 9 эмоций в одном стиле.", "A 3x3 sticker sheet of the person from the photo as a cute cartoon character with nine different emotions, thick white outlines, flat colors, transparent-looking white background."),
 (123, "pet-cartoon", "Питомец в стиле Pixar", "3D и стикеры", "Nano Banana 3", "banana3", 1, "1:1",
  "Мультяшный 3D-портрет вашей кошки или собаки.", "Render the pet from the photo as a Pixar-style 3D animated character, big expressive eyes, soft fur shading, cozy background."),
 (124, "chibi", "Чиби-аватар для соцсетей", "3D и стикеры", "Nano Banana 3", "banana3", 1, "1:1",
  "Милый аватар с вашими чертами.", "Create a chibi avatar of the person from the photo: big head, small body, glossy 3D look, pastel gradient background, clean render."),
 # --- кино-сцены (кадры для видео)
 (125, "cinema-rain", "Кино: ночной город под дождём", "Кино", "Nano Banana 3", "banana3", 1, "16:9",
  "Кинокадр, который затем оживает в Veo 3.1 или Kling.", "Cinematic widescreen still: the person from the photo walking along a rainy neon-lit Moscow street at night, reflections on asphalt, anamorphic lens flare, teal and orange grade. Use it as the first frame for a Veo 3.1 / Kling clip."),
 (126, "cinema-space", "Кино: космонавт на орбите", "Кино", "Nano Banana 3", "banana3", 1, "16:9",
  "Стартовый кадр для космического ролика.", "Cinematic still: the person from the photo in a white spacesuit floating beside a space station, Earth glowing below, sun flare, IMAX look. Start frame for a Veo 3.1 / Kling video."),
 (127, "cinema-west", "Кино: вестерн на закате", "Кино", "Nano Banana 3", "banana3", 1, "16:9",
  "Ковбойский кадр с пыльной дорогой.", "Cinematic western still: the person from the photo as a lone rider on a dusty road at sunset, long shadows, film grain, wide anamorphic frame. First frame for a Kling clip."),
 (128, "cinema-fantasy", "Кино: фэнтези-герой", "Кино", "Nano Banana 3", "banana3", 1, "16:9",
  "Эпический герой в древнем лесу.", "Epic fantasy still: the person from the photo as a hero in elven armor in an ancient glowing forest, volumetric light rays, cinematic depth. First frame for a Veo 3.1 clip."),
 # --- обложки и открытки
 (129, "birthday-card", "Открытка ко дню рождения", "Открытки", "Nano Banana 3", "banana3", 0, "4:5",
  "Праздничная открытка с шарами и конфетти.", "Festive birthday greeting card illustration: balloons, confetti, cake with candles, warm pastel palette, empty space in the centre for a greeting, no text."),
 (130, "music-cover", "Обложка трека или альбома", "Обложки", "Nano Banana Pro", "banana_pro", 0, "1:1",
  "Квадратная обложка для релиза.", "Album cover artwork: surreal neon-lit astronaut silhouette on a pink and violet gradient horizon, grain texture, bold minimal composition, no text."),
]
assert len(T) == 30 and len({t[0] for t in T}) == 30
