"""Original kid-safe drawable word bank for Hidden Artist.

Over 600 concrete, family-friendly words and short phrases split into easy and
harder groups, plus themed packs matching Chilling with Chai's shared packs.
Zero external dependencies — pure Python data and helpers.
"""

from typing import Dict, List, Tuple

_EASY_ANIMALS: List[str] = [
    "Cat", "Dog", "Fish", "Bird", "Duck", "Frog", "Bear", "Lion", "Tiger", "Elephant",
    "Giraffe", "Zebra", "Monkey", "Rabbit", "Turtle", "Snake", "Whale", "Shark", "Dolphin", "Octopus",
    "Penguin", "Owl", "Bat", "Bee", "Ant", "Ladybug", "Spider", "Snail", "Butterfly", "Dragonfly",
    "Pig", "Cow", "Sheep", "Goat", "Horse", "Chicken", "Rooster", "Mouse", "Fox", "Wolf",
    "Deer", "Panda", "Koala", "Kangaroo", "Camel", "Hippo", "Rhino", "Crocodile", "Crab", "Starfish",
    "Jellyfish", "Seal", "Swan", "Parrot", "Peacock", "Flamingo", "Eagle", "Squirrel", "Hedgehog", "Gorilla",
]

_EASY_FOOD: List[str] = [
    "Apple", "Banana", "Orange", "Grape", "Strawberry", "Watermelon", "Pineapple", "Cherry", "Lemon", "Pear",
    "Peach", "Mango", "Coconut", "Carrot", "Corn", "Broccoli", "Tomato", "Potato", "Onion", "Mushroom",
    "Pizza", "Burger", "Hot Dog", "Taco", "Sushi", "Pasta", "Sandwich", "Pancake", "Waffle", "Bread",
    "Cheese", "Egg", "Bacon", "Soup", "Salad", "Popcorn", "Pretzel", "French Fries", "Donut", "Cookie",
    "Cupcake", "Cake", "Pie", "Ice Cream", "Lollipop", "Candy", "Chocolate", "Milk", "Coffee", "Tea",
]

_EASY_EVERYDAY: List[str] = [
    "House", "Door", "Window", "Bed", "Chair", "Table", "Sofa", "Lamp", "Clock", "Mirror",
    "Cup", "Mug", "Spoon", "Fork", "Knife", "Plate", "Bowl", "Bottle", "Teapot", "Pan",
    "Broom", "Bucket", "Key", "Lock", "Bell", "Candle", "Book", "Pencil", "Pen", "Ruler",
    "Scissors", "Brush", "Comb", "Toothbrush", "Soap", "Towel", "Soap Bubble", "Umbrella", "Hat", "Cap",
    "Crown", "Shirt", "Dress", "Pants", "Sock", "Shoe", "Boot", "Glove", "Scarf", "Glasses",
    "Ring", "Watch", "Backpack", "Bag", "Phone", "Camera", "TV", "Radio", "Fan", "Battery",
]

_EASY_NATURE_WEATHER: List[str] = [
    "Sun", "Moon", "Star", "Cloud", "Rain", "Rainbow", "Snow", "Snowman", "Lightning", "Tornado",
    "Tree", "Leaf", "Flower", "Rose", "Sunflower", "Cactus", "Grass", "Bush", "Palm Tree", "Pine Tree",
    "Mountain", "Volcano", "Hill", "Island", "Beach", "Wave", "River", "Waterfall", "Lake", "Cave",
    "Rock", "Log", "Fire", "Campfire", "Feather", "Shell", "Acorn", "Nest", "Spider Web", "Bone",
]

_EASY_TRAVEL_FUN: List[str] = [
    "Car", "Bus", "Truck", "Train", "Bicycle", "Scooter", "Boat", "Ship", "Submarine", "Airplane",
    "Helicopter", "Rocket", "Tractor", "Ambulance", "Fire Truck", "Balloon", "Kite", "Yo-Yo", "Ball", "Soccer Ball",
    "Basketball", "Baseball", "Tennis", "Bowling", "Skateboard", "Sled", "Swing", "Slide", "Drum", "Guitar",
    "Piano", "Trumpet", "Bell Pepper", "Magnet", "Anchor", "Wheel", "Ladder", "Hammer", "Saw", "Screwdriver",
    "Bridge", "Tent", "Castle", "Tower", "Lighthouse", "Windmill", "Igloo", "Barn", "Fence", "Mailbox",
    "Heart", "Smile", "Ghost", "Robot", "Alien", "Dragon", "Dinosaur", "Unicorn", "Mermaid", "Pirate",
    "Wizard", "Ninja", "Queen", "King", "Snowflake", "Present", "Flag", "Trophy", "Medal", "Map",
    "Compass", "Diamond", "Coin", "Chest", "Mask", "Sword", "Shield", "Bow", "Arrow", "Wrench",
    "Plug", "Lightbulb", "Envelope", "Stamp", "Ticket", "Wallet", "Hanger", "Zipper", "Button", "Safety Pin",
    "Bandage", "Thermometer", "Stethoscope", "Wheelchair", "Stroller", "Crib", "High Chair", "Slide Whistle", "Megaphone", "Dice",
]

_HARD_ANIMALS_NATURE: List[str] = [
    "Chameleon", "Platypus", "Porcupine", "Armadillo", "Sloth", "Anteater", "Raccoon", "Skunk", "Otter", "Beaver",
    "Walrus", "Narwhal", "Stingray", "Seahorse", "Swordfish", "Lobster", "Hermit Crab", "Pelican", "Woodpecker", "Hummingbird",
    "Vulture", "Ostrich", "Toucan", "Chimpanzee", "Meerkat", "Wombat", "Cheetah", "Hyena", "Lemur", "Moose",
    "Bison", "Yak", "Llama", "Alpaca", "Reindeer", "Hamster", "Guinea Pig", "Ferret", "Chinchilla", "Tarantula",
    "Scorpion", "Centipede", "Caterpillar", "Praying Mantis", "Firefly", "Grasshopper", "Beetle", "Stinkbug", "Earthworm", "Clam",
    "Coral Reef", "Bamboo", "Bonsai", "Dandelion", "Venus Flytrap", "Tumbleweed", "Willow Tree", "Redwood", "Pinecone", "Moss",
    "Iceberg", "Glacier", "Geyser", "Canyon", "Sand Dune", "Oasis", "Swamp", "Cliff", "Avalanche", "Eclipse",
    "Northern Lights", "Meteor", "Comet", "Saturn", "Black Hole", "Constellation", "Coral", "Driftwood", "Quicksand", "Stalactite",
]

_HARD_ACTIONS: List[str] = [
    "Juggling", "Skydiving", "Surfing", "Snorkeling", "Skateboarding", "Rollerblading", "Ice Skating", "Skiing", "Snowboarding", "Rock Climbing",
    "Fishing", "Gardening", "Painting", "Baking", "Barbecue", "Vacuuming", "Mowing Lawn", "Ironing", "Sweeping", "Folding Laundry",
    "Walking Dog", "Riding Horse", "Jump Rope", "Hula Hoop", "Hopscotch", "Hide and Seek", "Tug of War", "Limbo", "Cartwheel", "Handstand",
    "Whistling", "Yawning", "Sneezing", "Snoring", "Shivering", "Sweating", "Blushing", "Winking", "Daydreaming", "Tip-Toeing",
    "High Five", "Handshake", "Salute", "Bowing", "Applauding", "Taking Selfie", "Texting", "Sleeping", "Tripping", "Slipping",
    "Balancing", "Digging", "Planting", "Watering", "Knitting", "Sewing", "Origami", "Chess Game", "Camping", "Picnic",
]

_HARD_PLACES_SCENES: List[str] = [
    "Library", "Museum", "Aquarium", "Planetarium", "Observatory", "Airport", "Train Station", "Harbor", "Bakery", "Grocery Store",
    "Hardware Store", "Barber Shop", "Dentist", "Hospital", "Classroom", "Science Lab", "Cafeteria", "Playground", "Treehouse", "Greenhouse",
    "Bowling Alley", "Arcade", "Roller Coaster", "Ferris Wheel", "Carousel", "Zip Line", "Water Park", "Lazy River", "Ski Lift", "Hot Air Balloon",
    "Drawbridge", "Skyscraper", "Pyramid", "Eiffel Tower", "Great Wall", "Statue of Liberty", "Stonehenge", "Colosseum", "Taj Mahal", "Space Station",
    "Coral Island", "Desert Island", "Jungle", "Savanna", "Tundra", "Underground Cave", "Cozy Attic", "Secret Tunnel", "Rooftop Garden", "Boardwalk",
]

_HARD_OBJECTS_IDEAS: List[str] = [
    "Telescope", "Microscope", "Binoculars", "Periscope", "Kaleidoscope", "Hourglass", "Sundial", "Metronome", "Barometer", "Thermos",
    "Hammock", "Chandelier", "Cuckoo Clock", "Grandfather Clock", "Music Box", "Phonograph", "Accordion", "Bagpipes", "Harp", "Xylophone",
    "Banjo", "Saxophone", "Trombone", "Tuba", "Harmonica", "Ukulele", "Tambourine", "Maracas", "Flute", "Violin",
    "Typewriter", "Sewing Machine", "Blender", "Waffle Iron", "Popcorn Maker", "Espresso Machine", "Toaster Oven", "Ceiling Fan", "Wind Chime", "Birdbath",
    "Scarecrow", "Wheelbarrow", "Watering Can", "Lawn Sprinkler", "Treadmill", "Dumbbells", "Trampoline", "Seesaw", "Monkey Bars", "Pinwheel",
    "Snow Globe", "Dreamcatcher", "Slinky", "Rubik's Cube", "Dominoes", "Boomerang", "Frisbee", "Snow Shovel", "Parachute", "Hovercraft",
    "Catapult", "Birdhouse", "Anchor Chain", "Life Jacket", "Buoy", "Lighthouse Beam", "Traffic Jam", "Detour", "Crosswalk", "Speed Bump",
    "Time Machine", "Flying Carpet", "Magic Lamp", "Crystal Ball", "Treasure Map", "Message Bottle", "Paper Airplane", "Origami Crane", "Domino Effect", "Echo",
    "Shadow", "Reflection", "Gravity", "Electricity", "Magnetism", "Hibernation", "Camouflage", "Migration", "Fossil", "Footprint",
    "Shortcut", "Balance Beam", "Finish Line", "Traffic Light", "Solar Panel", "Wind Turbine", "Satellite", "Radar Dish", "Subway Map", "Vending Machine",
    "Gumball Machine", "Claw Machine", "Photobooth", "Jukebox", "Neon Sign", "Fire Escape", "Escalator", "Revolving Door", "Bookshelf", "Filing Cabinet",
    "Safety Net", "Tightrope", "Trapeze", "Stage Curtain", "Spotlight", "Microphone Stand", "Drum Kit", "Sound Wave", "Bunk Bed", "Murphy Bed",
]

# Remove accidental non-concrete/duplicate phrasing cleanly at module build time
def _build_pack_entries(pack_id: str, prefix: str, items: List[Tuple[str, str]]) -> List[Dict]:
    return [
        {"id": f"ha-{prefix}-{idx + 1}", "word": word, "difficulty": diff, "pack": pack_id}
        for idx, (word, diff) in enumerate(items)
    ]


HIDDEN_ARTIST_PACKS: Dict[str, List[Dict]] = {
    "holiday": _build_pack_entries(
        "holiday",
        "hol",
        [
            ("Snowman Hat", "easy"),
            ("Candy Cane", "easy"),
            ("Stocking", "easy"),
            ("Wreath", "easy"),
            ("Ornament", "easy"),
            ("Sleigh", "easy"),
            ("Gingerbread Man", "easy"),
            ("Fireplace", "easy"),
            ("String Lights", "easy"),
            ("Hot Cocoa", "easy"),
            ("Jack-o-Lantern", "easy"),
            ("Turkey Dinner", "easy"),
            ("Party Balloon", "easy"),
            ("Birthday Cake", "easy"),
            ("Confetti", "easy"),
            ("Fireworks", "easy"),
            ("Sparkler", "easy"),
            ("Easter Egg", "easy"),
            ("Bunny Ears", "easy"),
            ("Gift Bow", "easy"),
            ("Gingerbread House", "hard"),
            ("Snow Fort", "hard"),
            ("New Year Countdown", "hard"),
            ("Parade Float", "hard"),
            ("Lantern Festival", "hard"),
            ("Holiday Sweater", "hard"),
            ("Carol Singers", "hard"),
            ("Mistletoe", "hard"),
            ("Cornucopia", "hard"),
            ("Snowball Fight", "hard"),
        ],
    ),
    "kids": _build_pack_entries(
        "kids",
        "kid",
        [
            ("Tree Frog", "easy"),
            ("Teddy Bear", "easy"),
            ("Toy Train", "easy"),
            ("Bubble Wand", "easy"),
            ("Crayon Box", "easy"),
            ("Lunchbox", "easy"),
            ("School Bus", "easy"),
            ("Chalkboard", "easy"),
            ("Sticker Star", "easy"),
            ("Paper Crown", "easy"),
            ("Goldfish Bowl", "easy"),
            ("Sandcastle", "easy"),
            ("Beach Bucket", "easy"),
            ("Popsicle", "easy"),
            ("Rubber Duck", "easy"),
            ("Pillow Fort", "hard"),
            ("Bouncy Castle", "hard"),
            ("Paper Boat", "hard"),
            ("Show and Tell", "hard"),
            ("Spell Bee", "hard"),
            ("Slime Jar", "hard"),
            ("Skate Park", "hard"),
            ("Lemonade Stand", "hard"),
            ("Finger Painting", "hard"),
            ("Treasure Hunt", "hard"),
            ("Musical Chairs", "hard"),
            ("Pinata", "hard"),
            ("Tooth Fairy", "hard"),
            ("Bedtime Story", "hard"),
            ("Gold Star", "easy"),
        ],
    ),
    "desi": _build_pack_entries(
        "desi",
        "desi",
        [
            ("Samosa", "easy"),
            ("Dosa", "easy"),
            ("Idli", "easy"),
            ("Chai Cup", "easy"),
            ("Mango Lassi", "easy"),
            ("Jalebi", "easy"),
            ("Ladoo", "easy"),
            ("Diya Lamp", "easy"),
            ("Rangoli", "easy"),
            ("Marigold Garland", "easy"),
            ("Lotus", "easy"),
            ("Bangle", "easy"),
            ("Saree", "easy"),
            ("Kurta", "easy"),
            ("Cricket Bat", "easy"),
            ("Wickets", "easy"),
            ("Auto Rickshaw", "easy"),
            ("Tabla", "easy"),
            ("Coconut Tree", "easy"),
            ("Banyan Tree", "easy"),
            ("Pani Puri", "hard"),
            ("Biryani Pot", "hard"),
            ("Tiffin Box", "hard"),
            ("Dholak", "hard"),
            ("Sitar", "hard"),
            ("Mehndi Hand", "hard"),
            ("Peacock Feather", "hard"),
            ("Carrom Board", "hard"),
            ("Cricket Umpire", "hard"),
            ("Monsoon Puddle", "hard"),
        ],
    ),
    "pop": _build_pack_entries(
        "pop",
        "pop",
        [
            ("Movie Ticket", "easy"),
            ("Popcorn Bucket", "easy"),
            ("Clapperboard", "easy"),
            ("Red Carpet", "easy"),
            ("Walkie Talkie", "easy"),
            ("Joystick", "easy"),
            ("Pixel Heart", "easy"),
            ("Headphones", "easy"),
            ("Cassette Tape", "easy"),
            ("Vinyl Record", "easy"),
            ("Boombox", "easy"),
            ("Sunglasses", "easy"),
            ("Cape", "easy"),
            ("Jetpack", "easy"),
            ("Magic Wand", "easy"),
            ("Spotlight Stage", "hard"),
            ("Film Reel", "hard"),
            ("Oscar Trophy", "hard"),
            ("Drive-In Theater", "hard"),
            ("Comic Book", "hard"),
            ("Speech Bubble", "hard"),
            ("Action Camera", "hard"),
            ("VR Headset", "hard"),
            ("Podcast Mic", "hard"),
            ("Autograph", "hard"),
            ("Green Screen", "hard"),
            ("Stunt Ramp", "hard"),
            ("Karaoke Night", "hard"),
            ("Plot Twist", "hard"),
            ("Backstage Pass", "hard"),
        ],
    ),
    "sankranti": _build_pack_entries(
        "sankranti",
        "snk",
        [
            ("Kite Spool", "easy"),
            ("Kite Tail", "easy"),
            ("Sugarcane", "easy"),
            ("Clay Pot", "easy"),
            ("Bonfire", "easy"),
            ("Rice Harvest", "easy"),
            ("Sesame Ball", "easy"),
            ("Cow Bell", "easy"),
            ("Farm Field", "easy"),
            ("Rooftop", "easy"),
            ("Morning Sun", "easy"),
            ("Banana Leaf", "easy"),
            ("Turmeric Pot", "easy"),
            ("Flower Basket", "easy"),
            ("Wind Gust", "easy"),
            ("Tangled Strings", "hard"),
            ("Kite String", "hard"),
            ("Bullock Cart", "hard"),
            ("Decorated Cow", "hard"),
            ("Sweet Pongal", "hard"),
            ("Makar Sankranti", "hard"),
            ("Village Courtyard", "hard"),
            ("Harvest Sheaf", "hard"),
            ("Festival Drum", "hard"),
            ("Chalk Rangoli", "hard"),
        ],
    ),
}


def _build_main_words() -> List[Dict]:
    easy_raw = _EASY_ANIMALS + _EASY_FOOD + _EASY_EVERYDAY + _EASY_NATURE_WEATHER + _EASY_TRAVEL_FUN
    hard_raw = _HARD_ANIMALS_NATURE + _HARD_ACTIONS + _HARD_PLACES_SCENES + _HARD_OBJECTS_IDEAS
    pack_seen = {
        c["word"].strip().lower()
        for pack in HIDDEN_ARTIST_PACKS.values()
        for c in pack
    }
    words: List[Dict] = []
    seen = set(pack_seen)
    for diff, pool in (("easy", easy_raw), ("hard", hard_raw)):
        prefix = "e" if diff == "easy" else "h"
        n = 1
        for raw in pool:
            clean = " ".join(str(raw).split()).strip()
            key = clean.lower()
            if not clean or key in seen:
                continue
            seen.add(key)
            words.append({"id": f"ha-{prefix}-{n}", "word": clean, "difficulty": diff, "pack": "classic"})
            n += 1
    return words


HIDDEN_ARTIST_WORDS: List[Dict] = _build_main_words()
