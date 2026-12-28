# shop.py - /shop, where members spend points, and /shopitems, where mods decide what's in it
#
# roles get handed out by the bot. everything else turns into a request that a mod approves or refunds.
# saving it all is in shop_store.py

import io
from contextlib import suppress
from typing import Optional

import discord
from discord import app_commands

from gravekeeper.shop_store import MAX_ITEMS, ShopItem

MENU_TIMEOUT = 600  # seconds

# a list longer than this won't fit in a discord message, so it goes in a file
MAX_LIST_LENGTH = 1900

# what /shopitems starter adds
STARTER_ITEMS = (
    ShopItem("Gamertag on stream", "Your name on the community list during the show", 150, question="Your gamertag"),
    ShopItem("Shoutout on stream", "The casters read out your shoutout", 500, question="What should they say?"),
    ShopItem(
        "Message to a team", "A team reads your message on stream before their game", 2500,
        question="Which team, and what's the message?", per_show=1,
    ),
    ShopItem("Merch", "Night Shift merch. A mod will message you about it", 15_000, stock=1),
)

ItemName = app_commands.Range[str, 1, 50]
Price = app_commands.Range[int, 1, 1_000_000]
Stock = app_commands.Range[int, 0, 1000]


def points_text(amount):
    return f"{amount} {'point' if amount == 1 else 'points'}"


def role_problem(role):
    # the reason the bot can't sell this role, or None if it's all good
    if role.permissions.value & discord.Permissions.elevated().value:
        return f"{role.mention} has mod permissions, so it can't be sold."
    if not role.guild.me.guild_permissions.manage_roles:
        return "I need the Manage Roles permission to give out roles. Turn it on in Server Settings > Roles."
    if role.is_default() or role.managed:
        return f"Discord doesn't let anyone hand out {role.mention}."
    if not role.is_assignable():
        return f"Drag my role above {role.mention} in Server Settings > Roles, or I can't give it out."
    return None


def purchase_problem(shop, member, item, now):
    # the reason they can't buy this, or None if it's all good
    guild_id = member.guild.id
    current = shop.item(guild_id, item.name)
    # someone else buying one doesn't count as a change
    if current is None or current._replace(stock=item.stock) != item:
        return "That item just changed. Open /shop again to see it."
    if item.role_id and member.get_role(item.role_id):
        return "You already have that role."
    if shop.is_waiting(guild_id, member.id, item.name):
        return "You already bought that and a mod still has to handle it."
    missing = item.price - shop.points.balance(guild_id, member.id)
    if missing > 0:
        return f"You need {points_text(missing)} more for that."
    if current.stock == 0:
        return "That's sold out."
    if shop.left(guild_id, item, now) == 0:
        return "That's sold out for this show."
    if item.role_id:
        role = member.guild.get_role(item.role_id)
        if role is None or role_problem(role):
            return "I can't give out that role right now. Let a mod know."
    return None


def left_text(shop, guild_id, item, now):
    # "3 left", whichever limit runs out first, or None if there's no limit
    this_show = shop.left(guild_id, item, now)
    if item.stock is not None and (this_show is None or item.stock <= this_show):
        return f"{item.stock} left"
    return None if this_show is None else f"{this_show} left for this show"


def shop_card(shop, guild_id, user_id, now):
    card = discord.Embed(
        title="Shop",
        description=f"You have {points_text(shop.points.balance(guild_id, user_id))} to spend. "
                    "Spending doesn't change your place on the leaderboard.",
        color=discord.Color.gold(),
    )
    for item in shop.items(guild_id):
        lines = [item.description]
        if item.role_id:
            lines.append(f"Gives you <@&{item.role_id}>")
        left = left_text(shop, guild_id, item, now)
        if left:
            lines.append(left)
        card.add_field(name=f"{item.name}: {points_text(item.price)}", value="\n".join(lines), inline=False)
    return card


@app_commands.command(name="shop", description="Spend your points. Your XP and rank stay the same")
@app_commands.guild_only()
async def shop_command(interaction: discord.Interaction):
    shop = interaction.client.shop
    if not shop.items(interaction.guild_id):
        await interaction.response.send_message("The shop is empty right now.", ephemeral=True)
        return
    await interaction.response.send_message(
        embed=shop_card(shop, interaction.guild_id, interaction.user.id, interaction.created_at),
        view=ShopMenu(shop.items(interaction.guild_id)),
        ephemeral=True,
    )


class ShopMenu(discord.ui.View):
    def __init__(self, items):
        super().__init__(timeout=MENU_TIMEOUT)
        self.items = {item.name: item for item in items}
        self.pick.options = [
            discord.SelectOption(label=item.name, value=item.name, description=points_text(item.price))
            for item in items
        ]

    @discord.ui.select(placeholder="Pick something to buy")
    async def pick(self, interaction, select):
        item = self.items[select.values[0]]
        problem = purchase_problem(interaction.client.shop, interaction.user, item, interaction.created_at)
        if problem:
            await interaction.response.send_message(problem, ephemeral=True)
            return
        left = interaction.client.shop.points.balance(interaction.guild_id, interaction.user.id) - item.price
        await interaction.response.edit_message(
            content=f"Buy {item.name} for {points_text(item.price)}? You'll have {left} left.",
            embed=None, view=ConfirmView(item),
        )


class ConfirmView(discord.ui.View):
    def __init__(self, item):
        super().__init__(timeout=MENU_TIMEOUT)
        self.item = item

    @discord.ui.button(label="Buy", style=discord.ButtonStyle.primary)
    async def buy(self, interaction, button):
        # a double click can get here twice, and only the first one should pay
        if self.is_finished():
            await interaction.response.defer()
            return
        if self.item.question:
            # the button stays on, in case they close the form and change their mind
            await interaction.response.send_modal(AnswerForm(self.item))
            return
        self.stop()
        await complete_purchase(interaction, self.item)

    @discord.ui.button(label="Back")
    async def back(self, interaction, button):
        shop = interaction.client.shop
        await interaction.response.edit_message(
            content=None,
            embed=shop_card(shop, interaction.guild_id, interaction.user.id, interaction.created_at),
            view=ShopMenu(shop.items(interaction.guild_id)),
        )


class AnswerForm(discord.ui.Modal):
    def __init__(self, item):
        super().__init__(title=item.name[:45])
        self.item = item
        self.answer = discord.ui.TextInput(max_length=200)
        self.add_item(discord.ui.Label(
            text=item.question, description="A mod checks it first. You get a refund if they say no",
            component=self.answer,
        ))

    async def on_submit(self, interaction):
        await complete_purchase(interaction, self.item, self.answer.value.strip())


async def complete_purchase(interaction, item, answer=None):
    # they might have spent the points in another window since the last check
    shop = interaction.client.shop
    problem = purchase_problem(shop, interaction.user, item, interaction.created_at)
    if item.question and not answer:
        problem = "You left the box empty."
    if problem:
        await interaction.response.edit_message(content=problem, view=None)
        return
    # take the points first and refund if it doesn't work out, so nobody gets anything for free
    purchase = shop.buy(interaction.guild_id, interaction.user.id, item, interaction.created_at, answer)
    try:
        await interaction.response.edit_message(content="One moment.", view=None)
        if item.role_id:
            await give_role(interaction, item, purchase)
            text = f"You bought {item.name}. The role is yours."
        else:
            await post_request(interaction, purchase, answer)
            text = f"You bought {item.name}. A mod will take it from here."
    except discord.HTTPException:
        shop.refund(purchase.id)
        text = "That didn't work, so you got your points back. Let a mod know."
    await interaction.edit_original_response(content=text)


async def give_role(interaction, item, purchase):
    await interaction.user.add_roles(discord.Object(item.role_id), reason=f"Shop purchase {purchase.id}")
    interaction.client.shop.approve(purchase.id)


async def post_request(interaction, purchase, answer):
    shop = interaction.client.shop
    channel = interaction.client.get_partial_messageable(
        shop.channel(interaction.guild_id), guild_id=interaction.guild_id
    )
    text = f"<@{purchase.user_id}> bought **{purchase.item_name}** for {points_text(purchase.price)}."
    if answer:
        text += f"\n> {discord.utils.escape_markdown(answer)}"
    message = await channel.send(
        text, view=request_buttons(purchase.id, "approve", "refund"),
        allowed_mentions=discord.AllowedMentions.none(), suppress_embeds=True,
    )
    shop.set_request(purchase.id, message.id)


def request_buttons(purchase_id, *actions):
    view = discord.ui.View(timeout=None)
    for action in actions:
        view.add_item(RequestButton(action, purchase_id))
    return view


class RequestButton(
    discord.ui.DynamicItem[discord.ui.Button], template=r"gravekeeper:shop:(?P<action>approve|refund):(?P<id>\d+)"
):
    # the purchase id is in the button itself, so old requests still work after a restart
    def __init__(self, action, purchase_id):
        super().__init__(discord.ui.Button(
            label=action.capitalize(),
            style=discord.ButtonStyle.success if action == "approve" else discord.ButtonStyle.secondary,
            custom_id=f"gravekeeper:shop:{action}:{purchase_id}",
        ))
        self.action = action
        self.purchase_id = purchase_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["action"], int(match["id"]))

    async def callback(self, interaction):
        if not interaction.permissions.manage_guild:
            await interaction.response.send_message("Only mods can handle requests.", ephemeral=True)
            return
        shop = interaction.client.shop
        refunded = self.action == "refund"
        change = shop.refund if refunded else shop.approve
        purchase = change(self.purchase_id, interaction.user.id)
        if purchase is None:
            await interaction.response.send_message("Someone already handled this one.", ephemeral=True)
            return
        result = "Refunded" if refunded else "Approved"
        await interaction.response.edit_message(
            content=f"{interaction.message.content}\n{result} by {interaction.user.mention}.",
            # approved ones can still be refunded, like when the show runs out of time
            view=None if refunded else request_buttons(purchase.id, "refund"),
            allowed_mentions=discord.AllowedMentions.none(),
        )
        await tell_buyer(interaction, purchase, refunded)


async def tell_buyer(interaction, purchase, refunded):
    text = f"Your {purchase.item_name} was {'refunded' if refunded else 'approved'}."
    # plenty of people have DMs turned off, and that's fine
    with suppress(discord.HTTPException):
        dm = await interaction.client.create_dm(discord.Object(purchase.user_id))
        await dm.send(f"{interaction.guild.name}: {text}")


async def suggest_items(interaction, typed):
    # fills in the item box while a mod types
    names = [item.name for item in interaction.client.shop.items(interaction.guild_id)]
    return [app_commands.Choice(name=name, value=name) for name in names if typed.lower() in name.lower()]


def new_item_problem(interaction, name, role):
    # the reason a mod can't add this item, or None if it's all good
    shop = interaction.client.shop
    if shop.item(interaction.guild_id, name):
        return f"There's already an item called {name}."
    if len(shop.items(interaction.guild_id)) >= MAX_ITEMS:
        return f"The shop is full. {MAX_ITEMS} items is the most Discord can show."
    if role is None:
        if shop.channel(interaction.guild_id) is None:
            return "Pick where requests go with /shopitems channel first, so mods know when someone buys this."
        return None
    # otherwise a mod could sell themselves a role they aren't allowed to give out
    is_owner = interaction.user.id == interaction.guild.owner_id
    if not is_owner and not (interaction.permissions.manage_roles and role < interaction.user.top_role):
        return f"You can only sell roles you could give out yourself, and {role.mention} isn't one."
    return role_problem(role)


class ShopItems(app_commands.Group):
    def __init__(self):
        super().__init__(
            name="shopitems",
            description="Change what's in the shop (needs Manage Server)",
            guild_only=True,
            default_permissions=discord.Permissions(manage_guild=True),
        )

    @app_commands.command(description="Put something in the shop")
    @app_commands.describe(
        name="What it's called", price="How many points it costs", description="What they get",
        role="A role I give out right away. Leave empty if a mod has to do something",
        question="Something the buyer has to type in, like their gamertag",
        per_show="How many can be sold for each show. Leave empty for no limit",
        stock="How many there are in total, like for merch. Leave empty if it never runs out",
    )
    async def add(
        self,
        interaction: discord.Interaction,
        name: ItemName,
        price: Price,
        description: app_commands.Range[str, 1, 100],
        role: Optional[discord.Role] = None,
        question: Optional[app_commands.Range[str, 1, 45]] = None,
        per_show: Optional[app_commands.Range[int, 1, 100]] = None,
        stock: Optional[Stock] = None,
    ):
        name, description, question = name.strip(), description.strip(), (question or "").strip() or None
        if name and description:
            problem = new_item_problem(interaction, name, role)
        else:
            problem = "It needs a name and a description."
        if role and question:
            problem = "Roles are given out right away, so nobody would see the answer. Pick a role or a question."
        if problem:
            await interaction.response.send_message(problem, ephemeral=True)
            return
        item = ShopItem(name, description, price, role.id if role else None, question, per_show, stock)
        interaction.client.shop.add_item(interaction.guild_id, item)
        await interaction.response.send_message(f"{name} is in the shop for {points_text(price)}.", ephemeral=True)

    @app_commands.command(description="Add the starting rewards: gamertag list, shoutout, message to a team, merch")
    async def starter(self, interaction: discord.Interaction):
        added = []
        for item in STARTER_ITEMS:
            problem = new_item_problem(interaction, item.name, None)
            if problem:
                continue
            interaction.client.shop.add_item(interaction.guild_id, item)
            added.append(f"{item.name}: {points_text(item.price)}")
        text = "\n".join(["Added to the shop:", *added]) if added else problem
        await interaction.response.send_message(text, ephemeral=True)

    @app_commands.command(description="Copy everything approved for this show, like the list of gamertags")
    @app_commands.describe(name="Which item")
    @app_commands.autocomplete(name=suggest_items)
    async def approved(self, interaction: discord.Interaction, name: ItemName):
        answers = interaction.client.shop.approved_answers(interaction.guild_id, name, interaction.created_at)
        text = "\n".join(answers)
        if not answers:
            await interaction.response.send_message(f"Nothing approved for {name} yet.", ephemeral=True)
        elif len(text) > MAX_LIST_LENGTH or "`" in text:
            file = discord.File(io.BytesIO(text.encode()), "approved.txt")
            await interaction.response.send_message(file=file, ephemeral=True)
        else:
            # a code block gets a copy button on desktop
            await interaction.response.send_message(f"```\n{text}\n```", ephemeral=True)

    @app_commands.command(description="Change what an item costs")
    @app_commands.describe(name="Which item", price="How many points it costs now")
    @app_commands.autocomplete(name=suggest_items)
    async def price(self, interaction: discord.Interaction, name: ItemName, price: Price):
        changed = interaction.client.shop.set_price(interaction.guild_id, name, price)
        await interaction.response.send_message(
            f"{name} now costs {points_text(price)}." if changed else f"There's no item called {name}.",
            ephemeral=True,
        )

    @app_commands.command(description="Change how many of an item are left")
    @app_commands.describe(name="Which item", stock="How many are left. Leave empty if it never runs out")
    @app_commands.autocomplete(name=suggest_items)
    async def stock(self, interaction: discord.Interaction, name: ItemName, stock: Optional[Stock] = None):
        changed = interaction.client.shop.set_stock(interaction.guild_id, name, stock)
        amount = "never runs out" if stock is None else f"has {stock} left"
        await interaction.response.send_message(
            f"{name} now {amount}." if changed else f"There's no item called {name}.", ephemeral=True
        )

    @app_commands.command(description="Take something out of the shop. People keep what they bought")
    @app_commands.describe(name="Which item")
    @app_commands.autocomplete(name=suggest_items)
    async def remove(self, interaction: discord.Interaction, name: ItemName):
        removed = interaction.client.shop.remove_item(interaction.guild_id, name)
        await interaction.response.send_message(
            f"{name} is out of the shop." if removed else f"There's no item called {name}.", ephemeral=True
        )

    @app_commands.command(description="Pick where purchases get posted for mods to handle")
    @app_commands.describe(channel="A channel only mods can see")
    async def channel(self, interaction: discord.Interaction, channel: discord.TextChannel):
        allowed = channel.permissions_for(interaction.guild.me)
        if not (allowed.view_channel and allowed.send_messages):
            await interaction.response.send_message(f"I'm not allowed to post in {channel.mention}.", ephemeral=True)
            return
        interaction.client.shop.set_channel(interaction.guild_id, channel.id)
        await interaction.response.send_message(f"Requests will be posted in {channel.mention}.", ephemeral=True)
