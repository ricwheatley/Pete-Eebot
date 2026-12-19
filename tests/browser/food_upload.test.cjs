// Exercise the shipped Food event handlers with a synthetic camera and transport.
// Run from the checkout with node tests/browser/food_upload.test.cjs.
const {test} = require("node:test");
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const vm = require("node:vm");
const {webcrypto} = require("node:crypto");

function food(uploadStatus, receipt) {
  const elements = new Map();
  const listeners = {};
  function find(id) {
    if (!elements.has(id)) elements.set(id, {
      addEventListener() {}, close() {}, setAttribute() {}, removeAttribute() {}, append() {}
    });
    return elements.get(id);
  }
  find("#food-state").content = {textContent:JSON.stringify({scope:"a".repeat(64)})};
  find("#photo-hint").value = "";
  find("#description").value = "Private unfinished meal";
  const root = {querySelector:find, addEventListener(name,fn) { listeners[name]=fn; }};
  const requests = [];
  const storage = new Map();
  const context = vm.createContext({
    document:{querySelector:()=>root, createElement:()=>({})},
    window:{scrollTo(){}, addEventListener(){}, setTimeout, clearTimeout},
    location:{href:"/console/food"}, navigator:{onLine:true}, crypto:webcrypto,
    sessionStorage:{setItem:storage.set.bind(storage), removeItem:storage.delete.bind(storage), getItem:storage.get.bind(storage)},
    prepareFoodPhoto:async()=>"synthetic", setupFoodProducts:()=>({}), readCookie:()=>"test",
    async timedResponse(url, options, read) {
      if (!options.body) throw new Error("Diary refresh unavailable");
      const command = JSON.parse(options.body);
      requests.push(command);
      if (command.action === "estimate") {
        assert.equal(url, "/console/food/estimate");
        return read({status:uploadStatus, json:async()=>JSON.parse("")});
      }
      assert.equal(url, "/console/food");
      return read({status:404, json:async()=>receipt});
    }
  });
  vm.runInContext(readFileSync("pete_e/static/food.js","utf8"), context);
  return {
    hint:find("#photo-hint"),
    send:(id="camera",files=[{}])=>listeners.change({target:{id,type:"file", files}}),
    requests, storage, notice:find("#food-status"), check:find("#check-receipt")
  };
}

for (const id of ["camera","library"]) {
  test(id + " sends only the explicit hint once, never on a receipt check", async()=>{
    const app = food(502,{error:{code:"not_found",correlation_id:"test"}});
    app.hint.value = "  rag pudding  ";
    await app.send(id,[]);
    assert.equal(app.requests.length,0);
    await app.send(id);
    assert.equal(app.requests[0].description,"rag pudding");
    assert.equal(app.requests[0].jpeg,"synthetic");
    assert.equal(app.hint.value,"");
    assert.equal(app.requests[1].description,undefined);
    assert.equal(app.requests[1].action,"check");
    app.hint.value = "  ";
    await app.send(id);
    assert.equal(app.requests[2].description,undefined);
    assert.equal(app.requests[2].jpeg,"synthetic");
  });
}

for (const status of [400,413,502]) {
  test("empty HTTP " + status + " survives a receipt miss without another upload", async()=>{
    const app = food(status,{error:{code:"not_found",correlation_id:"test"}});
    await app.send();
    const [upload,check] = app.requests;
    assert.deepEqual(app.requests.map(c=>c.action),["estimate","check"]);
    assert.equal(upload.event_id,check.event_id);
    assert.equal(check.jpeg,undefined);
    assert.match(app.notice.textContent,new RegExp("HTTP "+status));
    assert.match(app.notice.textContent,/No receipt/);
    assert.equal(app.storage.size,0);
  });
}

test("unrecognised 404 keeps the pending ID and blocks duplicate sends", async()=>{
  const app = food(400,{error:"proxy"});
  await app.send();
  await app.send();
  assert.deepEqual(app.requests.map(c=>c.action),["estimate","check"]);
  assert.deepEqual([...app.storage.values()],[app.requests[0].event_id]);
  assert.equal(app.check.hidden,false);
  assert.match(app.notice.textContent,/HTTP 400/);
});

test("large images step down until the JPEG fits the request budget", async()=>{
  const attempts = [];
  let closed = false;
  const bitmap = {width:3200,height:2400,close(){closed=true;}};
  const canvas = {
    getContext(){return {drawImage(){}};},
    toBlob(callback,type,quality) {
      attempts.push([this.width,this.height,quality]);
      callback({type,size:attempts.length===1 ? 164000 : 150000});
    }
  };
  const context = vm.createContext({
    createImageBitmap:async()=>bitmap,
    document:{createElement:()=>canvas},
    FileReader:class {
      readAsDataURL(blob) {
        this.result = "data:image/jpeg;base64," + Buffer.alloc(blob.size).toString("base64");
        this.onload();
      }
    }
  });
  vm.runInContext(readFileSync("pete_e/static/food_photo.js","utf8"),context);
  const jpeg = await context.prepareFoodPhoto({type:"image/jpeg",size:3200000});
  assert.equal(attempts.length,2);
  assert.equal(attempts[0][0]*3,attempts[0][1]*4);
  assert(attempts[0][0]>attempts[1][0] && attempts[0][2]>attempts[1][2]);
  assert(jpeg.length>0 && jpeg.length+1024<224*1024);
  assert(closed && canvas.width===0 && canvas.height===0);
});
