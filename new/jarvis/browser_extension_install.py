"""Assisted unpacked extension installation; no enterprise policy or browser security edits."""
from __future__ import annotations
import hashlib,os,subprocess,tempfile,uuid,json,re
from pathlib import Path

FILES={'manifest.json': '71377f437f9e9e27377cd44516c62d178f071a56277cf95ea39e06b72ea71172', 'native_association.js': 'ecee49972b242d1e349bd87156d89d0d1cad40f340aaaaf8ddfdd0ddfd72d6ac', 'player.js': '4f5d6f8f4b15b51930f7f863b41be7b9086855009dd4137a15be2056d38fbb69', 'popup.css': '5397894cc18db630641330d3be02a160d315a332ca8e31c379f332f18c3156ef', 'popup.html': 'f9d01e6c486a4c8bace227c5b53d6aec45ff200254717590337d1f6b8d86ba31', 'popup.js': 'ec7a2fce00f17db6ec4c76f6f4b60a988352ee8f8812e7e3487ce255e555e545', 'worker.js': '16cc03c085692b5359c4a983b65e6ffb728cc3829394b6ebd5e47620132a2c71', 'worker_core.js': '88734a0e677d166578b2794670f2513fa16a4e4aaf8f351673d1eefe605229dd'}
# Only the exact shipped 1.0.0 through 1.0.12 payloads are eligible for migration.
PREVIOUS_PACKAGES=({'manifest.json': 'c88a64751bea685d5537641457a52598a4d55415547e413d959dff8035ad4d89', 'player.js': 'b6d047d227b50409a889ae2eabb21add5fad36bed7d8d7ca01781f5d4f325404', 'popup.css': '5397894cc18db630641330d3be02a160d315a332ca8e31c379f332f18c3156ef', 'popup.html': '32c6850dff316332538923a9344dd92f9d28a2d15b1cbb40f52f7b589ac2e053', 'popup.js': 'a3e5a44ceea43414379eb7f507c5553ed16af2535070797581e6226774382e3b', 'worker.js': 'e10ae1871542b81678d45e40463707849c232fd51b0a93188e60ec0d84c358d1', 'worker_core.js': '23ff9a945049fb724696cf7dbba67480a5f5b444da21d069d9e6e85a4c096d5e'},)+({'manifest.json': '3af847645d2e66d9db74029b2cd108688ac2dbe2b235d2504d3876f2f4808963', 'player.js': '14d4c9617b43fcf0524e395ac971b4123118ba4c1cb34572cb8249c48b496f30', 'popup.css': '5397894cc18db630641330d3be02a160d315a332ca8e31c379f332f18c3156ef', 'popup.html': '32c6850dff316332538923a9344dd92f9d28a2d15b1cbb40f52f7b589ac2e053', 'popup.js': 'a3e5a44ceea43414379eb7f507c5553ed16af2535070797581e6226774382e3b', 'worker.js': '9f475b34b1b3c5885a792d4a2e0180bb026c6a54507fb6ab68790481a1e6140d', 'worker_core.js': '3c4e64fd8d2fae0f5d4f16df6233e3d75a4e7a773d036f0a06870de4148a5ac2'}, {'manifest.json': '904fa02e44eab0debfcc7b9ae2230ef77f0694bc9c8e9db20c3b1601e44cee3b', 'player.js': '14d4c9617b43fcf0524e395ac971b4123118ba4c1cb34572cb8249c48b496f30', 'popup.css': '5397894cc18db630641330d3be02a160d315a332ca8e31c379f332f18c3156ef', 'popup.html': '32c6850dff316332538923a9344dd92f9d28a2d15b1cbb40f52f7b589ac2e053', 'popup.js': 'a3e5a44ceea43414379eb7f507c5553ed16af2535070797581e6226774382e3b', 'worker.js': '9f475b34b1b3c5885a792d4a2e0180bb026c6a54507fb6ab68790481a1e6140d', 'worker_core.js': '4322587f2284b50b23d7eeef0b1fd45b285e315070c473d42c31d0b8d5792419'}, {'manifest.json': 'b84e62f3d351534b2c6591106490f1151b7f69d886d131e2c56cefeb7b2e8a1e', 'player.js': '14d4c9617b43fcf0524e395ac971b4123118ba4c1cb34572cb8249c48b496f30', 'popup.css': '5397894cc18db630641330d3be02a160d315a332ca8e31c379f332f18c3156ef', 'popup.html': '32c6850dff316332538923a9344dd92f9d28a2d15b1cbb40f52f7b589ac2e053', 'popup.js': 'a3e5a44ceea43414379eb7f507c5553ed16af2535070797581e6226774382e3b', 'worker.js': '9f475b34b1b3c5885a792d4a2e0180bb026c6a54507fb6ab68790481a1e6140d', 'worker_core.js': '8df02d67881c430a86b8ceafe020afcd55b37c9ed43f9c50252c2c6fa911a140'}, {'manifest.json': 'f0fb6a9cf3b12c5eb6613ee2fdeb38c0457c4928019803a58c91d31f4fb30772', 'player.js': 'a9315ceddb0dfc97d1732cfebed3d51df3e7750af508317fcc0812ba509e83cf', 'popup.css': '5397894cc18db630641330d3be02a160d315a332ca8e31c379f332f18c3156ef', 'popup.html': '32c6850dff316332538923a9344dd92f9d28a2d15b1cbb40f52f7b589ac2e053', 'popup.js': 'a3e5a44ceea43414379eb7f507c5553ed16af2535070797581e6226774382e3b', 'worker.js': '9f475b34b1b3c5885a792d4a2e0180bb026c6a54507fb6ab68790481a1e6140d', 'worker_core.js': '170b2347b6807ca0a183a52e53c9d2cc092b931b0a529215e91272826c08c183'}, {'manifest.json': '29debe9ec6aee169a4d7db4f69ad445769ebfe119b5938d2039fc7989ddccda2', 'player.js': 'a9315ceddb0dfc97d1732cfebed3d51df3e7750af508317fcc0812ba509e83cf', 'popup.css': '5397894cc18db630641330d3be02a160d315a332ca8e31c379f332f18c3156ef', 'popup.html': '32c6850dff316332538923a9344dd92f9d28a2d15b1cbb40f52f7b589ac2e053', 'popup.js': 'a3e5a44ceea43414379eb7f507c5553ed16af2535070797581e6226774382e3b', 'worker.js': '9f475b34b1b3c5885a792d4a2e0180bb026c6a54507fb6ab68790481a1e6140d', 'worker_core.js': '8031ddf7ed04426c8bf508ffab0ade98fca2dfe8925f111c7f0be9739b38753d'}, {'manifest.json': '040167019037a39a563c15ffc6e2b2ce2f01985fc046228919942f019c2749f1', 'player.js': 'a9315ceddb0dfc97d1732cfebed3d51df3e7750af508317fcc0812ba509e83cf', 'popup.css': '5397894cc18db630641330d3be02a160d315a332ca8e31c379f332f18c3156ef', 'popup.html': '32c6850dff316332538923a9344dd92f9d28a2d15b1cbb40f52f7b589ac2e053', 'popup.js': 'a3e5a44ceea43414379eb7f507c5553ed16af2535070797581e6226774382e3b', 'worker.js': '9f475b34b1b3c5885a792d4a2e0180bb026c6a54507fb6ab68790481a1e6140d', 'worker_core.js': '480bdf8b7e82f26a96a9385cb3b3e4cf470f99abfe9c12d8578bef8141a6e3ec'}, {'manifest.json': 'a29f4169ee04434645d7269b676023beaa791b701c837545fbac194de3ecad9a', 'player.js': '0bd53c45c8fad7c519b80a021b279f6e36e40b5e99a26cb2e72e6fb4b20b1a1b', 'popup.css': '5397894cc18db630641330d3be02a160d315a332ca8e31c379f332f18c3156ef', 'popup.html': '32c6850dff316332538923a9344dd92f9d28a2d15b1cbb40f52f7b589ac2e053', 'popup.js': 'a3e5a44ceea43414379eb7f507c5553ed16af2535070797581e6226774382e3b', 'worker.js': '9f475b34b1b3c5885a792d4a2e0180bb026c6a54507fb6ab68790481a1e6140d', 'worker_core.js': '462873bdcdd3f0cadfd48d9e2c4f82681a7c08a941073eae2a8166cf7d07de3b'}, {'manifest.json': '698de3c5e72d402f05dbec4bee9f0856bb09a7225270d6028f3cd2af27098fbe', 'player.js': '6266905b1d99d6e8d2a4673bd0e73eacd019ba870051eef6dd4c92bcd7dcf1d7', 'popup.css': '5397894cc18db630641330d3be02a160d315a332ca8e31c379f332f18c3156ef', 'popup.html': '32c6850dff316332538923a9344dd92f9d28a2d15b1cbb40f52f7b589ac2e053', 'popup.js': 'a3e5a44ceea43414379eb7f507c5553ed16af2535070797581e6226774382e3b', 'worker.js': '826cb890e0a6481a9a9cc84afa662475e4ef4a89b2d4c5c9db9bc8aa778b0f27', 'worker_core.js': '46bdebf9457812821852294a18120124a6998519fdda32916a5cf500e907df55'}, {'manifest.json': 'f31bfafd7faa5815e561825970ece2f99713b27cfbb9c698a88ccc69adbc79c3', 'player.js': 'fc758b80dd1d3b21a368cf5f6d1a3cd37755a29bd0bcdd47d035cca1109cd49a', 'popup.css': '5397894cc18db630641330d3be02a160d315a332ca8e31c379f332f18c3156ef', 'popup.html': '32c6850dff316332538923a9344dd92f9d28a2d15b1cbb40f52f7b589ac2e053', 'popup.js': 'a3e5a44ceea43414379eb7f507c5553ed16af2535070797581e6226774382e3b', 'worker.js': '826cb890e0a6481a9a9cc84afa662475e4ef4a89b2d4c5c9db9bc8aa778b0f27', 'worker_core.js': 'aa6d686f7c8829146a6339a23da72ec275c1e0d4d18ee6b50b28486f086a029c'}, {'manifest.json': '07fc5a39b4956b5c4933ff504f246dea89a77fb3c74e27ed4adc5dd46e22b2d5', 'player.js': 'b6d047d227b50409a889ae2eabb21add5fad36bed7d8d7ca01781f5d4f325404', 'popup.css': '5397894cc18db630641330d3be02a160d315a332ca8e31c379f332f18c3156ef', 'popup.html': '32c6850dff316332538923a9344dd92f9d28a2d15b1cbb40f52f7b589ac2e053', 'popup.js': 'a3e5a44ceea43414379eb7f507c5553ed16af2535070797581e6226774382e3b', 'worker.js': 'e10ae1871542b81678d45e40463707849c232fd51b0a93188e60ec0d84c358d1', 'worker_core.js': 'de31fd40f25519738a1d3a2edafcfe9be398451e3c0dbac8ca69088418fb3ecf'}, {'manifest.json': 'd894a7e443c766eefbd00eb4528da906940ffe32e93d9cec85b4887fe696aac1', 'player.js': 'b6d047d227b50409a889ae2eabb21add5fad36bed7d8d7ca01781f5d4f325404', 'popup.css': '5397894cc18db630641330d3be02a160d315a332ca8e31c379f332f18c3156ef', 'popup.html': '32c6850dff316332538923a9344dd92f9d28a2d15b1cbb40f52f7b589ac2e053', 'popup.js': 'a3e5a44ceea43414379eb7f507c5553ed16af2535070797581e6226774382e3b', 'worker.js': 'e10ae1871542b81678d45e40463707849c232fd51b0a93188e60ec0d84c358d1', 'worker_core.js': 'a94c8547e4950a20c259b79e8513eb0be460ba9977c7f66e84d6da4f2dfee836'})+({'manifest.json': '085de5226e84f9017d41a91af848cd828f1cb2b6fcfe83b3d1d2c106b3335b71', 'player.js': 'b6d047d227b50409a889ae2eabb21add5fad36bed7d8d7ca01781f5d4f325404', 'popup.css': '5397894cc18db630641330d3be02a160d315a332ca8e31c379f332f18c3156ef', 'popup.html': '32c6850dff316332538923a9344dd92f9d28a2d15b1cbb40f52f7b589ac2e053', 'popup.js': 'a3e5a44ceea43414379eb7f507c5553ed16af2535070797581e6226774382e3b', 'worker.js': 'e10ae1871542b81678d45e40463707849c232fd51b0a93188e60ec0d84c358d1', 'worker_core.js': '18963b0cf1411f8fc089ef6099e46778b8c06d8f8f9d9354f8c0d5f13d3a9184'},)
PREVIOUS_PACKAGES=PREVIOUS_PACKAGES+({'manifest.json': '46be481b884b365d708f002b870a29b6c9d934895f82b85051beeda999f3459d', 'player.js': 'a422dbaba867ac3bab0071d2d352bcd523d3198877ebbff2f58332de7924c444', 'popup.css': '5397894cc18db630641330d3be02a160d315a332ca8e31c379f332f18c3156ef', 'popup.html': '32c6850dff316332538923a9344dd92f9d28a2d15b1cbb40f52f7b589ac2e053', 'popup.js': 'a3e5a44ceea43414379eb7f507c5553ed16af2535070797581e6226774382e3b', 'worker.js': 'ab66b5e8bcc592e669cd19f5211b07f0f35e7517b345b724f20bef9ea52da1a4', 'worker_core.js': 'f6381805dabd04b73dcb914407690e2a1a236d4881772a7bee7f19ed62ff75cf'},)
PREVIOUS_PACKAGES=PREVIOUS_PACKAGES+({'manifest.json': '2cb9cc9f0d32bee714ac27fc0ef00a571e7db71b437f7ed5b0750b86ce92824e', 'native_association.js': 'd112a1515214baadd594c82555c2af32ad9cf45fb309f2806f8f11d009132ae3', 'player.js': 'a422dbaba867ac3bab0071d2d352bcd523d3198877ebbff2f58332de7924c444', 'popup.css': '5397894cc18db630641330d3be02a160d315a332ca8e31c379f332f18c3156ef', 'popup.html': 'f9d01e6c486a4c8bace227c5b53d6aec45ff200254717590337d1f6b8d86ba31', 'popup.js': '8ac4f4bcb6eb8d27114c8f278bc36852d6d803c6fe60efb99c50672e9500f78e', 'worker.js': '9781b2bf8c507558364656d377cb8e101d2644a28a000688be50f9245171956c', 'worker_core.js': '44538c1c71b98bb598d238dba38717251daa541d2ed3bc6244868a1c0f35cc61'},)
# 1.0.15 introduced the pinned public extension key retained by 1.0.16.
# Never create a second same-ID installation to upgrade this exact payload.
_SAME_ID_PREVIOUS_15=PREVIOUS_PACKAGES[-1]
_SAME_ID_PREVIOUS_16=({'manifest.json': 'ab3ba121de0818d9419af5c7ce388340a7ec0ebeb1358fb12130ca010b94f0ef', 'native_association.js': 'd065101afd045788615b9c36f01ab4668b245ebbcb3e8eaa30a3416e608be25b', 'player.js': '659e5c3c2ef7caeb0acd59bdf5b73a4393144031e9d751a60d5f7ca5945b21d4', 'popup.css': '5397894cc18db630641330d3be02a160d315a332ca8e31c379f332f18c3156ef', 'popup.html': 'f9d01e6c486a4c8bace227c5b53d6aec45ff200254717590337d1f6b8d86ba31', 'popup.js': '8ac4f4bcb6eb8d27114c8f278bc36852d6d803c6fe60efb99c50672e9500f78e', 'worker.js': '9781b2bf8c507558364656d377cb8e101d2644a28a000688be50f9245171956c', 'worker_core.js': '27a68bdd2631b81638ca9d2ec6bce05205d4bb5980871eaebc4e0434fd61fb99'}, {'manifest.json': 'daa067303e3aa75ce8f0250ab8ef67a6aa999e82301193af05c88990c762c3e4', 'native_association.js': 'd065101afd045788615b9c36f01ab4668b245ebbcb3e8eaa30a3416e608be25b', 'player.js': '649f272c7d322e1ca56d6d8d2c380cd9c255e9364285c4c861e23283d282808b', 'popup.css': '5397894cc18db630641330d3be02a160d315a332ca8e31c379f332f18c3156ef', 'popup.html': 'f9d01e6c486a4c8bace227c5b53d6aec45ff200254717590337d1f6b8d86ba31', 'popup.js': '71dfab307c4ad617c51da4fc3f34f2f9a29c406ca96758bbcd4dd686a565b84c', 'worker.js': '9781b2bf8c507558364656d377cb8e101d2644a28a000688be50f9245171956c', 'worker_core.js': '361a5c7a8799d457639e32d25f8afaf8a0803820120a2ef7e135fcf2a077717e'}, {'manifest.json': 'daa067303e3aa75ce8f0250ab8ef67a6aa999e82301193af05c88990c762c3e4', 'native_association.js': 'd065101afd045788615b9c36f01ab4668b245ebbcb3e8eaa30a3416e608be25b', 'player.js': '779656aa79748f6aecde24823b2bce5004bce0395c5abf3f9eddabd43203fa65', 'popup.css': '5397894cc18db630641330d3be02a160d315a332ca8e31c379f332f18c3156ef', 'popup.html': 'f9d01e6c486a4c8bace227c5b53d6aec45ff200254717590337d1f6b8d86ba31', 'popup.js': '71dfab307c4ad617c51da4fc3f34f2f9a29c406ca96758bbcd4dd686a565b84c', 'worker.js': '9781b2bf8c507558364656d377cb8e101d2644a28a000688be50f9245171956c', 'worker_core.js': '361a5c7a8799d457639e32d25f8afaf8a0803820120a2ef7e135fcf2a077717e'})
_SAME_ID_PREVIOUS_17={'manifest.json': 'ba265057359c487cab88fab7285d9e930a8b7aaf79ab932fe7bbc708db0736ce', 'native_association.js': '9e18717ec4fd696c07f22c1611f73fe44da43f3b13537f631899dc9b9c190426', 'player.js': '898ea4dace09b3d8ed3c0c2b4abf48376260bdb67ddf9682175c11679f96d4bf', 'popup.css': '5397894cc18db630641330d3be02a160d315a332ca8e31c379f332f18c3156ef', 'popup.html': 'f9d01e6c486a4c8bace227c5b53d6aec45ff200254717590337d1f6b8d86ba31', 'popup.js': '71dfab307c4ad617c51da4fc3f34f2f9a29c406ca96758bbcd4dd686a565b84c', 'worker.js': '9781b2bf8c507558364656d377cb8e101d2644a28a000688be50f9245171956c', 'worker_core.js': 'e1460addcdbc2dfd453650de39632c129d7d8ba254c6f5686ed887f497ee8c43'}
_SAME_ID_PREVIOUS_18={'manifest.json': '84012e5ce4f0ebd9d9fd7b1aa4ccbf5d441e58dac672f95577b45c5dd1ec7a57', 'native_association.js': 'daa39bda419b8aa5f24d83c19f96785d2a64691b2de16877877a3ab8b7b2e6a2', 'player.js': '43a48fc7a979089e9057036ddff4c70f75d1a8a4beed4df6257a6aeeca156184', 'popup.css': '5397894cc18db630641330d3be02a160d315a332ca8e31c379f332f18c3156ef', 'popup.html': 'f9d01e6c486a4c8bace227c5b53d6aec45ff200254717590337d1f6b8d86ba31', 'popup.js': '71dfab307c4ad617c51da4fc3f34f2f9a29c406ca96758bbcd4dd686a565b84c', 'worker.js': '9781b2bf8c507558364656d377cb8e101d2644a28a000688be50f9245171956c', 'worker_core.js': '7f4b4eee3f9914c872996c69fb7a661c8f87239d035651bcfa108b5dbe041620'}
_SAME_ID_PREVIOUS_19={'manifest.json': '14cd8802722094de5687df26263698850facda2bfd5e52be2c2229137cdf17b9', 'native_association.js': '9cc705f177360a5e505464edc7550696981248d6eeba7c231d610b0f6094fcdf', 'player.js': 'e38c4ba2e256eed705b4adecddf41ff8870df74eba3d2e51c1c53aa887af822b', 'popup.css': '5397894cc18db630641330d3be02a160d315a332ca8e31c379f332f18c3156ef', 'popup.html': 'f9d01e6c486a4c8bace227c5b53d6aec45ff200254717590337d1f6b8d86ba31', 'popup.js': '20508d654b6b51e88790a8aed5256375f3faba6ebddbfd4831914f2a2e7272b9', 'worker.js': '9781b2bf8c507558364656d377cb8e101d2644a28a000688be50f9245171956c', 'worker_core.js': 'cbdacc282143b3d19d96669d087fa886fe6acbce7ad609722774407c7aeb1bba'}
_SAME_ID_PREVIOUS_20={'manifest.json': '0fa07cc09df2b0a83c964fd86ce11d308c22b8b90aa49447ceb11c45ba0bb80b', 'native_association.js': 'a3e101ad32aab5c5a4e3aca72d636511bff6f12b8bd7b587f367a443a93187a2', 'player.js': '7ee29d5b3b6820b0216482213333d5af0f4f629f574bad99f45b80dcff739382', 'popup.css': '5397894cc18db630641330d3be02a160d315a332ca8e31c379f332f18c3156ef', 'popup.html': 'f9d01e6c486a4c8bace227c5b53d6aec45ff200254717590337d1f6b8d86ba31', 'popup.js': '8cd6c809ed4abf9069018f896a44e966307911431c5b07e2bde15b5e1c7be7ba', 'worker.js': 'eb4936782a44f469c1bae43645760ee525f6db3285837d60977b9b2e7cb5e9c8', 'worker_core.js': '7e5a45e48b57c491549a676efdd4d6346de53239ff9e93db5b06cedc8f789896'}
_SAME_ID_PREVIOUS_21={'manifest.json': 'fd753cb7b02f52ed0bd12a3d8ad3cf2ed063e862a9340a03c5b8b1d256ca0bf8', 'native_association.js': '50888fa10ed9830ade0cc4903f6b58fded696413f427f0c60faff77091cd1387', 'player.js': 'f5568f2aec4f0aef59dc4e9ea205ebe04ec6fa66442e0a878711b7d25098583c', 'popup.css': '5397894cc18db630641330d3be02a160d315a332ca8e31c379f332f18c3156ef', 'popup.html': 'f9d01e6c486a4c8bace227c5b53d6aec45ff200254717590337d1f6b8d86ba31', 'popup.js': '8cd6c809ed4abf9069018f896a44e966307911431c5b07e2bde15b5e1c7be7ba', 'worker.js': '8c29a0680e32f5cec07974865bb7b37b1e86c98668ca59aa10a0fa079dbb3c2e', 'worker_core.js': '1aaf1fe7b514a73d17304e8213986174dd4108f4cbf63bf6200f1cdc95e45c3f'}
_SAME_ID_PREVIOUS_22={'manifest.json': '1cb2b4f3138f4970881b3d13f7e380c7d438d9d75cc90404135df2f9cf855071', 'native_association.js': 'f3056e83ef823807296758f32379327936dcbf30cded08b87e10a40d25688bbc', 'player.js': '4f5d6f8f4b15b51930f7f863b41be7b9086855009dd4137a15be2056d38fbb69', 'popup.css': '5397894cc18db630641330d3be02a160d315a332ca8e31c379f332f18c3156ef', 'popup.html': 'f9d01e6c486a4c8bace227c5b53d6aec45ff200254717590337d1f6b8d86ba31', 'popup.js': 'ec7a2fce00f17db6ec4c76f6f4b60a988352ee8f8812e7e3487ce255e555e545', 'worker.js': 'feb2e59896cb2b0c3ad8c7c2f2772bc818ce3c42fb5d1580837e09a727c81eb5', 'worker_core.js': '5f9d547594cc00e01422b88f49e6f81ca8ac235d49e6175949399bdc2ecce3d3'}
_SAME_ID_PREVIOUS=(_SAME_ID_PREVIOUS_15,)+_SAME_ID_PREVIOUS_16+(_SAME_ID_PREVIOUS_17,_SAME_ID_PREVIOUS_18,_SAME_ID_PREVIOUS_19,_SAME_ID_PREVIOUS_20,_SAME_ID_PREVIOUS_21,_SAME_ID_PREVIOUS_22)
PREVIOUS_PACKAGES=PREVIOUS_PACKAGES+_SAME_ID_PREVIOUS_16+(_SAME_ID_PREVIOUS_17,_SAME_ID_PREVIOUS_18,_SAME_ID_PREVIOUS_19,_SAME_ID_PREVIOUS_20,_SAME_ID_PREVIOUS_21,_SAME_ID_PREVIOUS_22)
_SAME_ID_PREVIOUS_VERSIONS=("1.0.15","1.0.16","1.0.17","1.0.18","1.0.19","1.0.20","1.0.21","1.0.22")
_SAME_ID_CURRENT_VERSION="1.0.23"
BROWSERS={"edge":("msedge.exe","edge://extensions","Microsoft Corporation"),
          "chrome":("chrome.exe","chrome://extensions","Google LLC"),
          "opera_gx":("opera.exe","opera://extensions","Opera Norway AS")}


def _digest(data):return hashlib.sha256(data).hexdigest()


def _files(source,expected=None):
    expected=FILES if expected is None else expected
    source=Path(source)
    if not source.is_dir() or (source.is_symlink() or source.is_junction()) or set(p.name for p in source.iterdir())!=set(expected):
        raise ValueError("Invalid extension package")
    payload={}
    for name,digest in expected.items():
        p=source/name
        if p.is_symlink() or not p.is_file():raise ValueError("Invalid extension package")
        # Bounded read even if a verified leaf was replaced with a large file.
        with p.open("rb") as stream:data=stream.read(1_048_577)
        if len(data)>1_048_576 or _digest(data)!=digest:raise ValueError("Extension package does not match")
        payload[name]=data
    return payload


_VERSION=re.compile(r"(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){1,3}")

def package_version(source=None):
    """Expected shipped manifest version; never infer it from installed path."""
    folder=Path(source) if source is not None else Path(__file__).resolve().parents[1]/"assets"/"browser_extension"
    try:
        raw=_files(folder)["manifest.json"]
        if len(raw)>65_536:return None
        version=json.loads(raw.decode("utf8")).get("version")
        return version if type(version) is str and _VERSION.fullmatch(version) else None
    except (OSError,UnicodeError,ValueError,AttributeError):return None

def _known_version(payload):
    try:
        value=json.loads(payload["manifest.json"].decode("utf8")).get("version")
        return value if type(value) is str and _VERSION.fullmatch(value) else None
    except (KeyError,ValueError,UnicodeError,AttributeError):return None

def folder_version(path):
    """Read-only evidence for an exact known standard-folder payload."""
    try:return _known_version(_files(path))
    except (OSError,ValueError):pass
    known=_previous_package(path)
    if known is None:return None
    try:return _known_version(_files(path,known))
    except (OSError,ValueError):return None
def stable_folder():
    base=os.environ.get("LOCALAPPDATA")
    if not base:raise OSError("User local application folder unavailable")
    return Path(base)/"JARVISBrowserExtension"


def _native_local_appdata():
    """Resolve the OS-known local folder, never infer from a caller path."""
    if os.name!="nt":return None
    try:
        import ctypes as C,ctypes.wintypes as W
        shell=C.WinDLL("shell32",use_last_error=True)
        get=shell.SHGetFolderPathW
        get.argtypes=(W.HWND,C.c_int,W.HANDLE,W.DWORD,W.LPWSTR)
        get.restype=C.c_long
        buf=C.create_unicode_buffer(260)
        if get(None,0x001C,None,0,buf)!=0 or not buf.value:return None
        return Path(buf.value)
    except (OSError,AttributeError,ValueError):return None


def _plain_directory(path):
    """No alias/reparse components; canonical local directory only."""
    import stat
    path=Path(path)
    try:
        if not path.is_absolute() or not path.is_dir() or path.resolve(strict=True)!=path:return False
        for component in (path,*path.parents):
            info=component.lstat()
            if (component.is_symlink() or component.is_junction()
                    or getattr(info,"st_file_attributes",0)&getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0)):return False
        return True
    except (OSError,RuntimeError,ValueError):return False


def versioned_folder(source,*,local_appdata_provider=None):
    """Derive only the canonical same-parent folder from the pinned manifest."""
    version=package_version(source)
    if version is None:raise InstallError("package_integrity")
    try:
        stable=stable_folder()
        local=(local_appdata_provider or _native_local_appdata)()
        local=Path(local) if local is not None else None
        if (local is None or stable.name!="JARVISBrowserExtension" or stable.parent!=local
                or not _plain_directory(local)):
            raise ValueError("Local folder not canonical")
    except (OSError,RuntimeError,ValueError):raise InstallError("folder_unavailable") from None
    return local/("JARVISBrowserExtension-"+version)


def _same_id_folders(source,*,local_appdata_provider=None):
    """Exact re-usable historical folder names, never profile discovery."""
    if package_version(source)!=_SAME_ID_CURRENT_VERSION:raise InstallError("package_integrity")
    current=versioned_folder(source,local_appdata_provider=local_appdata_provider)
    return tuple(current.parent/("JARVISBrowserExtension-"+v) for v in _SAME_ID_PREVIOUS_VERSIONS)


def _same_id_previous(path):
    """Return the exact known prior hash dictionary or None."""
    for expected in _SAME_ID_PREVIOUS:
        try:
            payload=_files(path,expected)
            if _known_version(payload) in _SAME_ID_PREVIOUS_VERSIONS:return expected
        except (OSError,ValueError):pass
    return None


def _current(path):
    try:_files(path);return True
    except (OSError,ValueError):return False


def verified_prepared(source,folder,*,alternate=False,local_appdata_provider=None):
    """Exact current package and unique native-local same-ID path; read only."""
    try:
        if type(alternate) is not bool or type(folder) not in (str,type(Path())):return None
        version=package_version(source)
        if version is None:return None
        stable=stable_folder();fresh=versioned_folder(source,local_appdata_provider=local_appdata_provider)
        dest=Path(folder); prior=_same_id_folders(source,local_appdata_provider=local_appdata_provider) if version==_SAME_ID_CURRENT_VERSION else ()
        allowed=(fresh,)+prior if alternate else (stable,)
        if dest not in allowed or not _plain_directory(dest):return None
        if version==_SAME_ID_CURRENT_VERSION:
            if any(_present(p) for p in (fresh,)+prior if p!=dest):return None
            if dest!=stable and _present(stable) and (_current(stable) or _same_id_previous(stable) or _previous_package(stable) is None):return None
        return version if package_version(dest)==version else None
    except (InstallError,OSError,TypeError,ValueError,RuntimeError):return None


def _require_current(folder,version):
    if version is None or package_version(folder)!=version:
        raise InstallError("prepared_integrity")


def _prepare_alternate(source,stable,*,local_appdata_provider=None):
    """Fresh exact same-ID package only when stable is verified different-ID legacy."""
    stable_before=_previous_package(stable)
    if stable!=stable_folder() or stable_before is None or _same_id_previous(stable) or not _plain_directory(stable):raise InstallError("folder_conflict")
    target=versioned_folder(source,local_appdata_provider=local_appdata_provider)
    old_paths=_same_id_folders(source,local_appdata_provider=local_appdata_provider)
    if any(_present(p) for p in old_paths):raise InstallError("folder_conflict")
    if _present(target):
        try:_files(target)
        except (OSError,ValueError):raise InstallError("alternate_folder_conflict") from None
    def no_duplicate():
        return (not any(_present(p) for p in old_paths) and _plain_directory(stable)
                and _previous_package(stable)==stable_before)
    try:folder,state,_=_prepare_result(source,target,allow_update=False,target_guard=no_duplicate)
    except (OSError,ValueError):raise InstallError("alternate_folder_conflict") from None
    return folder,("alternate_existing" if state=="existing" else "alternate_prepared"),False
def _present(path):
    return path.exists() or path.is_symlink() or path.is_junction()


def _previous_package(path):
    for known in PREVIOUS_PACKAGES:
        try:_files(path,known)
        except (OSError,ValueError):continue
        return known
    return None


def _browsers_idle():
    """Read-only process-name snapshot; never kills/restarts a browser."""
    if os.name!="nt":return False
    try:
        import ctypes as C,ctypes.wintypes as W
        class PROCESSENTRY32W(C.Structure):
            _fields_=[("dwSize",W.DWORD),("cntUsage",W.DWORD),("th32ProcessID",W.DWORD),
                      ("th32DefaultHeapID",C.c_size_t),("th32ModuleID",W.DWORD),("cntThreads",W.DWORD),
                      ("th32ParentProcessID",W.DWORD),("pcPriClassBase",W.LONG),("dwFlags",W.DWORD),
                      ("szExeFile",W.WCHAR*260)]
        k=C.WinDLL("kernel32",use_last_error=True)
        k.CreateToolhelp32Snapshot.argtypes=(W.DWORD,W.DWORD);k.CreateToolhelp32Snapshot.restype=W.HANDLE
        k.Process32FirstW.argtypes=(W.HANDLE,C.POINTER(PROCESSENTRY32W));k.Process32FirstW.restype=W.BOOL
        k.Process32NextW.argtypes=(W.HANDLE,C.POINTER(PROCESSENTRY32W));k.Process32NextW.restype=W.BOOL
        k.CloseHandle.argtypes=(W.HANDLE,);k.CloseHandle.restype=W.BOOL
        snapshot=k.CreateToolhelp32Snapshot(2,0)
        if not snapshot or snapshot==C.c_void_p(-1).value:return False
        try:
            row=PROCESSENTRY32W();row.dwSize=C.sizeof(row)
            if not k.Process32FirstW(snapshot,C.byref(row)):return False
            while True:
                if row.szExeFile.casefold() in ("msedge.exe","chrome.exe","opera.exe","opera_gx.exe"):return False
                if not k.Process32NextW(snapshot,C.byref(row)):
                    return C.get_last_error()==18 # ERROR_NO_MORE_FILES
        finally:k.CloseHandle(snapshot)
    except (AttributeError,OSError,ValueError):
        return False


def _require_idle(check):
    try:idle=check() is True
    except Exception:idle=False
    if not idle:raise InstallError("browser_running_update")


def _prepare_result(source,dest,*,allow_update=False,browser_idle=None,previous_only=None,target_guard=None):
    """Prepare verified files or explicitly migrate an exact known old package.
    Updates are blocked while Edge/Chrome/Opera run. Never overwrite unknown files.
    The old directory is preserved as a sibling backup; uncertain outcomes fail
    closed. A process snapshot is not an atomic lock against later starts.
    """
    payload=_files(source)
    dest=Path(dest)
    old=None
    def guard():
        if target_guard is not None and target_guard() is not True:raise InstallError("folder_conflict")
    guard()
    if _present(dest):
        try:_files(dest);return dest,"existing",False
        except (OSError,ValueError):
            if allow_update is True:old=_previous_package(dest)
            if old is None or previous_only is not None and old!=previous_only:
                raise ValueError("Unrecognized existing extension package")
    elif previous_only is not None:
        raise ValueError("Prior identity folder missing")
    check=browser_idle or _browsers_idle
    if old is not None:_require_idle(check)
    if not dest.parent.is_dir():raise OSError("User local application folder unavailable")
    stage=Path(tempfile.mkdtemp(prefix=".jarvis-extension-",dir=dest.parent))
    try:
        for name,data in payload.items():(stage/name).write_bytes(data)
        _files(stage)
        if old is None:
            guard()
            if _present(dest):raise ValueError("Extension destination appeared during preparation")
            stage.rename(dest)
            _files(dest)
            return dest,"prepared",False
        # Revalidate both browser-idle state and the previous exact tree
        # immediately before renaming. No browser process is stopped here.
        _files(dest,old);guard();_require_idle(check)
        backup=dest.with_name(dest.name+".previous-"+uuid.uuid4().hex)
        if _present(backup):raise OSError("Backup destination conflict")
        dest.rename(backup)
        try:
            _files(backup,old)
            guard();_require_idle(check)
            if _present(dest):raise InstallError("update_recovery_needed")
            stage.rename(dest)
        except Exception as exc:
            # Roll back only into an absent destination. Never remove an
            # unexpected replacement or overwrite someone else's files.
            if _present(dest):raise InstallError("update_recovery_needed") from None
            try:_files(backup,old);backup.rename(dest)
            except (OSError,ValueError):raise InstallError("update_recovery_needed") from None
            if isinstance(exc,InstallError):raise
            raise InstallError("folder_write") from None
        try:_files(dest);_files(backup,old)
        except (OSError,ValueError):raise InstallError("update_recovery_needed") from None
        return dest,"updated",True
    finally:
        # Clean only our known staging leaves. Unexpected additions are
        # preserved for safety rather than recursively deleted.
        if stage.exists():
            for name in FILES:
                leaf=stage/name
                if leaf.is_file() and not leaf.is_symlink():leaf.unlink()
            try:stage.rmdir()
            except OSError:pass


def prepare(source,dest,*,allow_update=False,browser_idle=None):
    """Backwards-compatible Path-returning package preparation API."""
    return _prepare_result(source,dest,allow_update=allow_update,browser_idle=browser_idle)[0]


class InstallError(Exception):
    """Public stage marker; no machine credentials or paths in error text."""
    def __init__(self,stage):
        self.stage=stage
        super().__init__(stage)


def _signature(exe,publisher):
    # Native Windows trust is primary. No PowerShell, no module dependency.
    from .windows_publisher import verify_publisher
    return verify_publisher(exe,publisher)


def _target(kind,discover,verify):
    if kind not in BROWSERS:raise InstallError("unsupported_browser")
    filename,url,publisher=BROWSERS[kind]
    try:candidates=[t for t in discover() if t.key==kind]
    except Exception:raise InstallError("browser_discovery") from None
    if len(candidates)!=1:raise InstallError("browser_missing")
    try:exe=Path(candidates[0].exe).resolve(strict=True)
    except (OSError,RuntimeError,ValueError):raise InstallError("browser_path") from None
    if not exe.is_absolute() or exe.name.casefold()!=filename or not exe.is_file():
        raise InstallError("browser_path")
    try:verified=verify(exe,publisher)
    except Exception:raise InstallError("browser_signature") from None
    if not verified:raise InstallError("browser_signature")
    return exe,url


def _prepare_current_identity(source,stable,*,allow_update,browser_idle,allow_alternate,local_appdata_provider):
    """Update exactly one pinned same-ID path in place; don't inspect browser profiles."""
    if stable!=stable_folder():raise InstallError("folder_conflict")
    old_paths=_same_id_folders(source,local_appdata_provider=local_appdata_provider)
    fresh=versioned_folder(source,local_appdata_provider=local_appdata_provider);versions=old_paths+(fresh,)
    stable_present=_present(stable);stable_same=stable_present and (_current(stable) or _same_id_previous(stable) is not None)
    stable_legacy=stable_present and not stable_same and _previous_package(stable) is not None
    if stable_present and not(stable_same or stable_legacy):raise InstallError("folder_conflict")
    present=tuple(p for p in versions if _present(p))
    if any(not(_current(p) or (p!=fresh and _same_id_previous(p) is not None)) for p in present):raise InstallError("alternate_folder_conflict")
    if len(present)+int(stable_same)>1:raise InstallError("folder_conflict")
    if stable_same or present:
        dest=stable if stable_same else present[0];alternate=dest!=stable
        if alternate and allow_alternate is not True:raise InstallError("folder_conflict")
        previous=_same_id_previous(dest)
        if not _current(dest) and (previous is None or allow_update is not True):raise InstallError("folder_conflict")
        if not _plain_directory(dest):raise InstallError("folder_conflict")
        def unique():
            if not _plain_directory(dest.parent) or any(_present(p) for p in versions if p!=dest):return False
            if not alternate:return True
            return not _present(stable) or (not _current(stable) and not _same_id_previous(stable) and _previous_package(stable) is not None)
        folder,state,backup=_prepare_result(source,dest,allow_update=allow_update,browser_idle=browser_idle,previous_only=previous,target_guard=unique)
        # Reused prior paths must be reloaded rather than loaded twice.
        # A fresh exact path may have been prepared but never loaded; the
        # existing manager helper checks duplicate identity before Load unpacked.
        return folder,("alternate_existing" if alternate else state),backup,alternate and dest!=fresh,state=="updated"
    if stable_legacy:
        if allow_update is not True or allow_alternate is not True:raise InstallError("folder_conflict")
        folder,state,backup=_prepare_alternate(source,stable,local_appdata_provider=local_appdata_provider)
        return folder,state,backup,False,False
    def no_duplicate():return not any(_present(p) for p in versions)
    folder,state,backup=_prepare_result(source,stable,allow_update=False,target_guard=no_duplicate)
    return folder,state,backup,False,False


def install(kind,source,*,dest=None,discover=None,verify=None,launch=None,open_folder=None,allow_update=False,browser_idle=None,allow_alternate=False,local_appdata_provider=None):
    """Explicit click only. Prepare files and open exact manager; never claim installed."""
    if discover is None:
        from .browser_setup import discover_browsers as discover
    verify=verify or _signature
    exe,url=_target(kind,discover,verify)
    version=package_version(source)
    if version is None:raise InstallError("package_integrity")
    try:target=Path(dest or stable_folder())
    except Exception:raise InstallError("folder_unavailable") from None
    if _present(target):
        try:_files(target)
        except Exception:
            if allow_update is not True or _previous_package(target) is None:
                raise InstallError("folder_conflict") from None
    same_identity_path=False;same_identity_updated=False
    try:
        if version==_SAME_ID_CURRENT_VERSION and dest is None:
            folder,package_state,backup_preserved,same_identity_path,same_identity_updated=_prepare_current_identity(
                source,target,allow_update=allow_update,browser_idle=browser_idle,
                allow_alternate=allow_alternate,local_appdata_provider=local_appdata_provider)
        else:
            folder,package_state,backup_preserved=_prepare_result(source,target,allow_update=allow_update,browser_idle=browser_idle)
    except InstallError:raise
    except Exception:raise InstallError("folder_write") from None
    def require_route():
        _require_current(folder,version)
        if dest is None and version==_SAME_ID_CURRENT_VERSION:
            alternate=package_state in ("alternate_prepared","alternate_existing")
            if verified_prepared(source,folder,alternate=alternate,local_appdata_provider=local_appdata_provider)!=version:
                raise InstallError("prepared_integrity")
    require_route()
    folder_open=False
    try:
        (open_folder or os.startfile)(str(folder));folder_open=True
    except (AttributeError,OSError):
        pass
    require_route()
    try:
        if launch is None:
            subprocess.Popen([str(exe),url],shell=False)
        else:launch([str(exe),url])
        page_open=True
    except OSError:
        page_open=False
    # The manager may already have been requested; do not advertise a stale
    # or previous known payload as the files just verified for this release.
    require_route()
    return {"folder":str(folder),"folder_open":folder_open,"page_open":page_open,"manager_url":url,
            "package_state":package_state,"backup_preserved":backup_preserved,
            "prepared_version":version,"active_path_confirmed":False,
            "stable_preserved":package_state in ("alternate_prepared","alternate_existing"),
            "same_identity_path":same_identity_path,"same_identity_updated":same_identity_updated,
            "reload_required":same_identity_path or same_identity_updated}

# Isolated UIA assistant: no policies/registry, browser approval clicks,
# clipboard, generic key simulation, or fallback after a mutation timeout.
ASSIST_HELPER_SHA256='0e8d3b0b6d2401099ee547dcf6857b081135097a7acb75c50b9fe796cc932a27'
_ASSIST_STATUS={"manual_required","permission_required","timeout","unsupported","skipped"}
_ASSIST_STAGES={"manager","duplicate","enable_dev_mode","load_unpacked","folder","selection","verification","unknown",
                "desktop_unavailable","browser_window_unknown","foreground_not_browser","foreground_browser_mismatch",
                "foreground_not_manager","selected_tab_unavailable","document_unavailable","multiple_active_docs"}


def _assist_result(result,status,stage):
    # The native helper cannot attest the installed extension's identity or
    # permission grant from the manager's name alone; pairing remains required.
    return {**result,"assist_status":status,"assist_stage":stage,
            "loaded":False,"needs_manual":True}


def _on_input_desktop():
    """Read only: never switch or open another desktop for input."""
    if os.name!="nt":return False
    try:
        import ctypes as C,ctypes.wintypes as W
        u=C.WinDLL("user32",use_last_error=True);k=C.WinDLL("kernel32",use_last_error=True)
        k.GetCurrentThreadId.restype=W.DWORD
        u.GetThreadDesktop.argtypes=(W.DWORD,);u.GetThreadDesktop.restype=W.HANDLE
        u.OpenInputDesktop.argtypes=(W.DWORD,W.BOOL,W.DWORD);u.OpenInputDesktop.restype=W.HANDLE
        u.GetUserObjectInformationW.argtypes=(W.HANDLE,C.c_int,C.c_void_p,W.DWORD,C.POINTER(W.DWORD))
        u.GetUserObjectInformationW.restype=W.BOOL
        u.CloseDesktop.argtypes=(W.HANDLE,);u.CloseDesktop.restype=W.BOOL
        def name(handle):
            if not handle:return None
            buf=C.create_unicode_buffer(256);needed=W.DWORD()
            return buf.value if u.GetUserObjectInformationW(handle,2,buf,C.sizeof(buf),C.byref(needed)) else None
        own=name(u.GetThreadDesktop(k.GetCurrentThreadId()))
        inp=u.OpenInputDesktop(0,False,1) # DESKTOP_READOBJECTS, never SWITCHDESKTOP
        if not inp:return False
        try:
            actual=name(inp)
            return bool(own and actual and own==actual)
        finally:u.CloseDesktop(inp)
    except (AttributeError,OSError,ValueError):
        return False


def assist_install(kind,source,*,consent=False,discover=None,verify=None,
                   launch=None,run=None,helper=None,desktop_check=None,browser_idle=None,local_appdata_provider=None):
    """One explicit informed button. No assistance if consent is absent."""
    if consent is not True:
        return _assist_result({"folder":"","folder_open":False,"page_open":False,
                               "manager_url":""},"skipped","manager")
    # Explicit click must be on the actual interactive desktop. A background
    # service/isolated agent cannot safely open or operate the user's manager.
    check=desktop_check or _on_input_desktop
    try:interactive=check() is True
    except Exception:interactive=False
    if not interactive:raise InstallError("desktop_unavailable")
    helper=Path(helper or Path(__file__).resolve().parents[1]/"ExtensionSetup.exe")
    try:
        valid=(not helper.is_symlink() and helper.is_file() and
               _digest(helper.read_bytes())==ASSIST_HELPER_SHA256)
    except OSError:
        valid=False
    if not valid:
        raise InstallError("assist_helper_integrity")
    verified_launch=[]
    def open_manager(argv):
        verified_launch.append(tuple(argv))
        if launch is None:
            subprocess.Popen(argv,shell=False)
        else:
            launch(argv)
    def no_explorer(_):
        # Keep the manager in front; manual UI can offer Copy path.
        raise OSError("not requested")
    verification=verify or _signature
    result=install(kind,source,discover=discover,verify=verification,launch=open_manager,
                   open_folder=no_explorer,allow_update=True,browser_idle=browser_idle,allow_alternate=True,local_appdata_provider=local_appdata_provider)
    # Recheck exact app-owned path and current package after install, and
    # before EVERY final result path (including timeout/unknown). A failed
    # proof never exposes an unverified path or authorizes pairing.
    def confirm_prepared():
        version=verified_prepared(source,result.get("folder"),
                                  alternate=result.get("stable_preserved") is True,
                                  local_appdata_provider=local_appdata_provider)
        if version is None or result.get("prepared_version")!=version:
            raise InstallError("prepared_integrity")
    def checked_result(status,stage):
        confirm_prepared()
        return _assist_result(result,status,stage)
    confirm_prepared()
    # Opera GX uses Chromium extensions, but the UIA helper is only attested
    # for Edge and Chrome. Open the verified manager and require user loading.
    if kind=="opera_gx":
        return checked_result("manual_required","manager")
    if result.get("same_identity_updated") is True or result.get("same_identity_path") is True:
        # Do not claim a duplicate browser card; it was not inspected.
        # Existing manager UI can reload it manually, not Load unpacked twice.
        return checked_result("manual_required","manager")
    if not result.get("page_open") or len(verified_launch)!=1:
        return checked_result("manual_required","manager")
    exe,manager=verified_launch[0]
    if manager!=BROWSERS[kind][1]:
        return checked_result("manual_required","manager")
    try:
        # Re-attest executable and stable payload after preparation, before
        # any UI mutation. C# repeats payload checks immediately before select.
        if not verification(Path(exe),BROWSERS[kind][2]):
            return checked_result("manual_required","manager")
        if verified_prepared(source,result["folder"],alternate=result.get("stable_preserved") is True,
                             local_appdata_provider=local_appdata_provider)!=result.get("prepared_version"):
            return checked_result("manual_required","folder")
        _files(Path(result["folder"]))
        if _digest(helper.read_bytes())!=ASSIST_HELPER_SHA256:
            return checked_result("manual_required","manager")
    except Exception:
        return checked_result("manual_required","folder")
    # The desktop may have changed while the browser was starting. Do not
    # attempt any UI action after a lock/switch; leave prepared files intact.
    try:interactive=check() is True
    except Exception:interactive=False
    if not interactive:return checked_result("manual_required","desktop_unavailable")
    confirm_prepared()
    argv=[str(helper),"--consent-enable-and-load",str(exe),manager,str(result["folder"])]
    try:
        runner=run or subprocess.run
        p=runner(argv,capture_output=True,text=True,encoding="utf8",errors="strict",
                 timeout=40,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),shell=False)
    except subprocess.TimeoutExpired:
        return checked_result("timeout","unknown")
    except (OSError,UnicodeError):
        return checked_result("manual_required","unknown")
    raw=p.stdout.strip() if p.returncode==0 and isinstance(p.stdout,str) else ""
    status,sep,stage=raw.partition(":")
    if sep!=":" or status not in _ASSIST_STATUS or stage not in _ASSIST_STAGES:
        return checked_result("manual_required","unknown")
    # Unexpected foreground after an action may be a user change or an
    # approval dialog; do not claim we identified a permission request.
    if status=="permission_required":
        status="manual_required"
    return checked_result(status,stage)
