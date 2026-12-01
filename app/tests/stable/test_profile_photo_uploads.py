from io import BytesIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.template.loader import render_to_string
from django.urls import reverse
from django_scopes import scope
from PIL import Image

from eventyay.orga.forms.cfp import CfPGeneralSettingsForm
from eventyay.person.forms.profile import SpeakerProfileForm


pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def photo_storage(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path


def photo_upload(name='speaker.png', color='blue'):
    image = BytesIO()
    Image.new('RGB', (500, 500), color).save(image, format='PNG')
    return SimpleUploadedFile(name, image.getvalue(), content_type='image/png')


def profile_data(user):
    return {'fullname': user.fullname, 'email': user.email, 'biography': 'Speaker biography'}


def test_required_photo_cannot_be_replaced_by_retired_checkbox(event, user):
    with scope(event=event):
        event.cfp.fields['avatar']['visibility'] = 'required'
        event.cfp.save(update_fields=['fields'])
        form = SpeakerProfileForm(user=user, event=event, data={**profile_data(user), 'get_gravatar': 'on'})
        assert 'get_gravatar' not in form.fields
        assert not form.is_valid()
        assert form.errors['avatar'] == ['Please provide a speaker photo!']


def test_upload_replace_preserve_and_delete_speaker_photo(event, user, mocker):
    request = mocker.patch('requests.sessions.Session.request')
    with scope(event=event):
        form = SpeakerProfileForm(user=user, event=event, data=profile_data(user), files={'avatar': photo_upload()})
        assert form.is_valid(), form.errors
        form.save()
        user.refresh_from_db()
        assert user.avatar.storage.exists(user.avatar.name)
        assert user.avatar_thumbnail.storage.exists(user.avatar_thumbnail.name)
        assert user.avatar_thumbnail_tiny.storage.exists(user.avatar_thumbnail_tiny.name)
        original = user.avatar.name

        event.cfp.fields['avatar']['visibility'] = 'required'
        event.cfp.save(update_fields=['fields'])
        unchanged = SpeakerProfileForm(user=user, event=event, data=profile_data(user))
        assert unchanged.is_valid(), unchanged.errors
        unchanged.save()
        user.refresh_from_db()
        assert user.avatar.name == original
        assert user.get_avatar_url()

        replacement = SpeakerProfileForm(
            user=user,
            event=event,
            data=profile_data(user),
            files={'avatar': photo_upload('replacement.png', 'red')},
        )
        assert replacement.is_valid(), replacement.errors
        replacement.save()
        user.refresh_from_db()
        assert user.avatar.name != original
        assert user.avatar.storage.exists(user.avatar.name)
        assert user.avatar_thumbnail.storage.exists(user.avatar_thumbnail.name)
        assert user.avatar_thumbnail_tiny.storage.exists(user.avatar_thumbnail_tiny.name)

        event.cfp.fields['avatar']['visibility'] = 'optional'
        event.cfp.save(update_fields=['fields'])
        delete = SpeakerProfileForm(user=user, event=event, data={**profile_data(user), 'avatar-clear': 'on'})
        assert delete.is_valid(), delete.errors
        delete.save()
        user.refresh_from_db()
        assert not user.avatar
        assert not user.avatar_thumbnail
        assert not user.avatar_thumbnail_tiny
    request.assert_not_called()


def test_stored_photo_is_kept_when_photo_field_is_hidden(event, user):
    user.avatar.save('previously-retrieved.png', photo_upload())
    stored_name = user.avatar.name
    with scope(event=event):
        event.cfp.fields['avatar']['visibility'] = 'do_not_ask'
        event.cfp.save(update_fields=['fields'])
        form = SpeakerProfileForm(user=user, event=event, data=profile_data(user))
        assert 'avatar' not in form.fields
        assert form.is_valid(), form.errors
        form.save()
    user.refresh_from_db()
    assert user.avatar.name == stored_name
    assert user.avatar.storage.exists(stored_name)


@pytest.mark.parametrize('has_photo', [False, True])
def test_photo_widget_only_previews_stored_photo(event, user, has_photo):
    if has_photo:
        user.avatar.save('cached-photo.png', photo_upload())
    with scope(event=event):
        form = SpeakerProfileForm(user=user, event=event)
        html = render_to_string('common/avatar.html', {'user': user, 'form': form})
        general_settings = CfPGeneralSettingsForm(obj=event, read_only=False)
    assert 'gravatar' not in html.lower()
    assert 'cfp_enable_gravatar' not in general_settings.fields
    assert 'type="file"' in html
    if has_photo:
        assert user.avatar_url in html


@pytest.mark.parametrize('page', ['profile', 'photo-settings', 'account'])
def test_profile_pages_do_not_offer_gravatar(organizer_client, event, page):
    event.talks_published = True
    event.save(update_fields=['talks_published'])
    urls = {
        'profile': event.urls.user,
        'photo-settings': reverse(
            'orga:cfp.field.settings',
            kwargs={'organizer': event.organizer.slug, 'event': event.slug, 'field': 'avatar'},
        ),
        'account': reverse('eventyay_common:account.general'),
    }
    response = organizer_client.get(urls[page], follow=True)
    assert response.status_code == 200
    assert 'gravatar' not in response.content.decode().lower()
    assert 'gravatar' not in response.get('Content-Security-Policy', '').lower()
